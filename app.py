"""資産・不動産書類の一次監査プロトタイプ。

アップロードされたPDFを Gemini に渡し、一覧表と確認事項を表示する。
架空データ専用。実在の個人情報は扱わない。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import time
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv(Path(__file__).resolve().parent / ".env")

MODEL_ID = "gemini-4-hydrogen"
TITLE = "資産・不動産書類 AI一次監査プロトタイプ"
DISCLAIMER = "※本プロトタイプは架空データ専用です。実在の個人情報・顧問先データは入力しないでください。"
SAMPLE_DIR = Path(__file__).resolve().parent / "dummy_pdfs"
SAMPLE_FILES = ("dummy_touki.pdf", "dummy_kazei.pdf", "dummy_bank.pdf")
SAMPLE_BUTTON = "サンプル書類（架空の登記簿・課税明細・通帳）で今すぐ試す"

ROW_FIELDS = [
    ("source_file", "書類名"),
    ("category", "種別"),
    ("item", "項目"),
    ("value", "内容"),
    ("note", "補足"),
]

AUDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "rows": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "source_file": {"type": "string"},
                    "category": {"type": "string"},
                    "item": {"type": "string"},
                    "value": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["source_file", "category", "item", "value", "note"],
            },
        },
        "alerts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "severity": {"type": "string", "enum": ["高", "中", "低"]},
                    "summary": {"type": "string"},
                    "evidence": {"type": "string"},
                    "action": {"type": "string"},
                },
                "required": ["severity", "summary", "evidence", "action"],
            },
        },
        "email": {
            "type": "object",
            "properties": {
                "subject": {"type": "string"},
                "body": {"type": "string"},
            },
            "required": ["subject", "body"],
        },
    },
    "required": ["rows", "alerts", "email"],
}

AUDIT_INSTRUCTIONS = """
あなたは税理士事務所の一次監査アシスタントです。渡されたPDFはすべて架空のテスト書類です。
各PDFの直前に、そのファイル名を示してあります。この1回の返答で、一覧・アラート・確認メールをすべて返してください。

厳守するルール:
- 書類に書かれている事実だけを使う。書かれていない氏名、金額、日付、関係性、用途は推測で補わない。
- 書類から読み取れない項目は、その欄に「書類に記載なし（別途確認が必要）」と書く。
- 数値と文言は、書類の表記をそのまま引用する。

1. rows: 資産・不動産・口座の統合一覧。書類にあれば必ず行にする。
   - 不動産の所在、地番、地目、地積（登記と課税は別の行）
   - 所有者ごとの氏名と持分
   - 固定資産税評価額、課税標準額
   - 口座名義、金融機関、口座番号
   - 定額・定期で繰り返している振込（相手、金額、日付のパターン）
   source_file はファイル名、category は「不動産」「預貯金」「その他」のいずれか、
   item は項目名、value は単位つきの原文、note は突合の手がかりを短く書く。

2. alerts: 税理士が確認すべきリスク・不備。各要素に次の4つを必ず入れる。
   - severity: 「高」「中」「低」のいずれか。面積・金額・名義の食い違いは「高」。共有名義や、同一相手への定額振込が続くものは「中」。参考情報は「低」。
   - summary: 指摘内容の要約。
   - evidence: 判断の根拠。必ずファイル名と、該当する記載・数値を引用する。例: dummy_touki.pdf の地積「120.50㎡」と dummy_kazei.pdf の面積「118.00㎡」が一致していない。
   - action: 事務所側が次に行う確認アクション。
   該当がなければ alerts は空配列にする。

3. email: 担当者が顧問先へそのまま送れる確認メール。
   - subject: 件名。
   - body: 本文。丁寧なビジネス敬語にする。
   - 「名義預金の疑い」「不正」「脱税」のような税務上の強い断定は本文に書かない。
   - 事実の確認をやわらかく頼む。例: 「毎月15日のヤマダ ジロウ様宛のお振込について、ご用途やご関係性を確認させていただけますでしょうか。」
   - 指摘が複数あれば、番号を付けて1通にまとめる。指摘がなければ、書類受領の御礼と、現時点で追加確認がない旨の短い文面にする。
""".strip()


def api_key_is_missing(api_key: str | None) -> bool:
    if not api_key:
        return True
    placeholder = "ここにキーを貼る"
    return api_key.strip() in {"", placeholder}


def normalize_alert(alert: dict) -> dict:
    severity = str(alert.get("severity") or "中")
    if severity not in {"高", "中", "低"}:
        severity = "中"
    return {
        "severity": severity,
        "summary": str(alert.get("summary") or ""),
        "evidence": str(alert.get("evidence") or ""),
        "action": str(alert.get("action") or ""),
    }


def parse_audit(response) -> dict:
    parsed = getattr(response, "parsed", None)
    if isinstance(parsed, dict):
        data = parsed
    else:
        text = (response.text or "").strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text.removeprefix("json").strip()
        data = json.loads(text)
    rows = data.get("rows") if isinstance(data, dict) else None
    alerts = data.get("alerts") if isinstance(data, dict) else None
    email = data.get("email") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not isinstance(alerts, list) or not isinstance(email, dict):
        raise RuntimeError("Geminiの返事を表の形にできませんでした。")
    return {
        "rows": rows,
        "alerts": [normalize_alert(alert) for alert in alerts if isinstance(alert, dict)],
        "email": {
            "subject": str(email.get("subject") or ""),
            "body": str(email.get("body") or ""),
        },
    }


def normalize_documents(documents: list[tuple[str, bytes]]) -> tuple[tuple[str, bytes], ...]:
    """同じファイルの組み合わせなら、並び順が違っても同じキーになるようにする。"""
    return tuple(sorted(documents, key=lambda item: (item[0], hashlib.sha256(item[1]).hexdigest())))


def document_fingerprint(documents: tuple[tuple[str, bytes], ...]) -> tuple[tuple[str, str], ...]:
    return tuple((name, hashlib.sha256(data).hexdigest()) for name, data in documents)


@st.cache_data(show_spinner=False)
def analyze_documents(api_key: str, documents: tuple[tuple[str, bytes], ...]) -> dict:
    """PDFのバイト列を Gemini に渡し、一覧とアラートを返す。"""
    contents: list = []
    for name, data in documents:
        contents.append(f"次のPDFのファイル名は「{name}」です。")
        contents.append(types.Part.from_bytes(data=data, mime_type="application/pdf"))
    contents.append(AUDIT_INSTRUCTIONS)

    client = genai.Client(api_key=api_key)
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model=MODEL_ID,
                contents=contents,
                config=types.GenerateContentConfig(
                    thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.HIGH),
                    response_mime_type="application/json",
                    response_json_schema=AUDIT_SCHEMA,
                    max_output_tokens=16384,
                ),
            )
            return parse_audit(response)
        except Exception as error:
            last_error = error
            detail = f"{type(error).__name__}: {error}"
            busy = any(token in detail for token in ("503", "UNAVAILABLE", "high demand"))
            if busy and attempt < 2:
                time.sleep(8)
                continue
            raise
    raise RuntimeError("Geminiから結果を取得できませんでした。") from last_error


def rows_to_frame(rows: list[dict]) -> pd.DataFrame:
    records = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        records.append({label: str(row.get(key, "") or "") for key, label in ROW_FIELDS})
    return pd.DataFrame(records, columns=[label for _key, label in ROW_FIELDS])


def alerts_to_frame(alerts: list[dict]) -> pd.DataFrame:
    columns = ["重要度", "指摘内容", "判断の根拠", "確認すべき実務アクション"]
    records = []
    for alert in alerts:
        if not isinstance(alert, dict):
            continue
        item = normalize_alert(alert)
        records.append(
            {
                "重要度": item["severity"],
                "指摘内容": item["summary"],
                "判断の根拠": item["evidence"],
                "確認すべき実務アクション": item["action"],
            }
        )
    return pd.DataFrame(records, columns=columns)


def build_workbook(rows: pd.DataFrame, alerts: pd.DataFrame) -> bytes:
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        rows.to_excel(writer, index=False, sheet_name="統合一覧")
        alerts.to_excel(writer, index=False, sheet_name="確認事項")
    return buffer.getvalue()


def load_sample_documents() -> list[tuple[str, bytes]]:
    """dummy_pdfs の架空PDFを、アップロードと同じ形で読み込む。"""
    documents = []
    missing = []
    for name in SAMPLE_FILES:
        path = SAMPLE_DIR / name
        if not path.is_file():
            missing.append(name)
            continue
        documents.append((name, path.read_bytes()))
    if missing:
        raise FileNotFoundError("サンプルPDFが見つかりません: " + "、".join(missing))
    return documents


def run_audit(api_key: str, documents: list[tuple[str, bytes]]) -> None:
    prepared = normalize_documents(documents)
    fingerprint = document_fingerprint(prepared)
    from_cache = fingerprint in st.session_state.completed_audits
    st.write("読み込むファイル: " + "、".join(name for name, _data in prepared))
    spinner = "同じ書類の前回結果を表示しています…" if from_cache else "PDFを読み、gemini-4-hydrogen に確認しています…"
    with st.spinner(spinner):
        try:
            result = analyze_documents(api_key, prepared)
        except Exception as error:
            st.session_state.audit_result = None
            st.session_state.audit_from_cache = False
            show_failure(error)
            return
    st.session_state.completed_audits.add(fingerprint)
    st.session_state.audit_result = result
    st.session_state.audit_from_cache = from_cache


def show_failure(error: Exception) -> None:
    detail = str(error)
    if "429" in detail or "RESOURCE_EXHAUSTED" in detail or "quota" in detail.lower():
        st.warning("今日の無料枠の上限に達しました。時間をおいてから、もう一度ボタンを押してください。")
    elif "503" in detail or "UNAVAILABLE" in detail or "high demand" in detail:
        st.warning("Geminiは今混み合っています。数十秒待ってから、もう一度ボタンを押してください。")
    elif "401" in detail or "403" in detail or "API key" in detail or "API_KEY" in detail:
        st.error("APIキーが拒否されました。.env のキーを確認して保存し、ページを再読み込みしてください。")
    else:
        st.error("AIチェックに失敗しました。")
    st.caption(detail)


def alert_message(alert: dict) -> str:
    item = normalize_alert(alert)
    summary = item["summary"] or "（要約なし）"
    evidence = item["evidence"] or "書類に記載なし（別途確認が必要）"
    action = item["action"] or "書類に記載なし（別途確認が必要）"
    return (
        f"**重要度：{item['severity']}**\n\n"
        f"**指摘内容**\n{summary}\n\n"
        f"**判断の根拠**\n{evidence}\n\n"
        f"**確認すべき実務アクション**\n{action}"
    )


def show_alert(alert: dict) -> None:
    severity = normalize_alert(alert)["severity"]
    message = alert_message(alert)
    if severity == "高":
        st.error(message)
    elif severity == "低":
        st.info(message)
    else:
        st.warning(message)


def remember_email_draft(result: dict) -> None:
    """新しい監査結果のときだけ下書きを入れ、手直しした文面は消さない。"""
    email = result.get("email") if isinstance(result.get("email"), dict) else {}
    marker = json.dumps(
        {"subject": email.get("subject", ""), "body": email.get("body", "")},
        ensure_ascii=False,
        sort_keys=True,
    )
    if st.session_state.get("email_marker") == marker:
        return
    st.session_state.email_marker = marker
    st.session_state.mail_subject = str(email.get("subject") or "")
    st.session_state.mail_body = str(email.get("body") or "")


def render_email(result: dict) -> None:
    st.subheader("顧問先への確認メール下書き")
    st.caption("左で文章を直せます。右の枠はクリックするとコピーできます。")
    remember_email_draft(result)
    editor, copy_box = st.columns(2)
    with editor:
        subject = st.text_area("件名", key="mail_subject", height=80)
        body = st.text_area("本文", key="mail_body", height=360)
    with copy_box:
        st.caption("件名")
        st.code(subject or "（件名なし）", language=None)
        st.caption("本文")
        st.code(body or "（本文なし）", language=None)


def render_result(result: dict) -> None:
    rows = rows_to_frame(result["rows"])
    alerts = alerts_to_frame(result["alerts"])

    if st.session_state.get("audit_from_cache"):
        st.caption("同じ書類の前回結果です。APIは呼び出していません。")

    st.subheader("① 抽出した資産・不動産・口座情報")
    if rows.empty:
        st.info("一覧にできる項目がありませんでした。")
    else:
        st.dataframe(rows, use_container_width=True, hide_index=True)
    st.download_button(
        "Excelでダウンロード（.xlsx）",
        data=build_workbook(rows, alerts),
        file_name="資産不動産_一次監査.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    st.subheader("② 税理士が確認すべきリスク・不備")
    visible = [alert for alert in result["alerts"] if isinstance(alert, dict)]
    if not visible:
        st.success("書類間の矛盾や、定額振込・共有名義の指摘はありませんでした。")
    else:
        for alert in visible:
            show_alert(alert)

    render_email(result)


def main() -> None:
    st.set_page_config(page_title=TITLE, page_icon="📄", layout="wide")
    st.title(TITLE)
    st.caption(f"モデル: {MODEL_ID}　／　google-genai")

    api_key = os.getenv("GEMINI_API_KEY")
    if api_key_is_missing(api_key):
        st.error(".env の GEMINI_API_KEY がまだ入っていません。キーを保存してから、ページを再読み込みしてください。")
        st.caption(DISCLAIMER)
        return

    if "audit_result" not in st.session_state:
        st.session_state.audit_result = None
    if "completed_audits" not in st.session_state:
        st.session_state.completed_audits = set()
    if "audit_from_cache" not in st.session_state:
        st.session_state.audit_from_cache = False

    st.markdown("用意してある架空の3書類で、すぐに結果を見られます。")
    if st.button(SAMPLE_BUTTON):
        try:
            run_audit(api_key.strip(), load_sample_documents())
        except FileNotFoundError as error:
            st.session_state.audit_result = None
            st.error(str(error))

    st.markdown(
        "自分で用意したPDFを試すときは、登記事項証明書、固定資産税の課税明細書、"
        "預金通帳などを、まとめて下の枠へドラッグしてください。"
    )
    uploads = st.file_uploader(
        "PDFファイル（複数可）",
        type=["pdf"],
        accept_multiple_files=True,
        help="架空のサンプルPDFをまとめてドロップできます。",
    )
    if st.button("AIチェックを実行", type="primary"):
        if not uploads:
            st.warning("先にPDFを1つ以上追加してください。")
        else:
            documents = [(file.name, file.getvalue()) for file in uploads]
            run_audit(api_key.strip(), documents)

    if st.session_state.audit_result:
        render_result(st.session_state.audit_result)

    st.divider()
    st.markdown(f"**{DISCLAIMER}**")


if __name__ == "__main__":
    main()
