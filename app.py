"""資産・不動産書類の一次監査プロトタイプ。

アップロードされたPDFを Gemini に渡し、一覧表と確認事項を表示する。
架空データ専用。実在の個人情報は扱わない。
"""

from __future__ import annotations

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
                    "severity": {"type": "string", "enum": ["error", "warning"]},
                    "message": {"type": "string"},
                },
                "required": ["severity", "message"],
            },
        },
    },
    "required": ["rows", "alerts"],
}

AUDIT_INSTRUCTIONS = """
あなたは税理士事務所の一次監査アシスタントです。渡されたPDFはすべて架空のテスト書類です。
各PDFの直前に、そのファイル名を示してあります。書類に書かれている事実だけを使い、推測で数字を作らないでください。

次の2つを返してください。

1. rows: 資産・不動産・口座の統合一覧。次の内容は、書類にあれば必ず行にしてください。
   - 不動産の所在、地番、地目、地積（登記と課税を別の行にする）
   - 所有者ごとの氏名と持分
   - 固定資産税評価額、課税標準額
   - 口座名義、金融機関、口座番号
   - 定額・定期で繰り返している振込（相手、金額、日付のパターン）
   source_file にはファイル名、category は「不動産」「預貯金」「その他」のいずれか、
   item は項目名、value は書類の表記を単位つきでそのまま、note は突合の手がかりを短く書く。

2. alerts: 税理士が確認すべきリスク・不備。message は日本語で、どの書類のどの数字が根拠かを書く。
   - 書類のあいだで面積・金額・所在・名義が食い違う: severity は error
   - 不動産が共有名義（持分が複数人）: severity は warning
   - 同一相手への定額振込が毎月続いているなど、名義預金（本人資金を別名義へ移している疑い）があり得る: severity は warning
   該当がなければ alerts は空配列にする。
""".strip()


def api_key_is_missing(api_key: str | None) -> bool:
    if not api_key:
        return True
    placeholder = "ここにキーを貼る"
    return api_key.strip() in {"", placeholder}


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
    if not isinstance(rows, list) or not isinstance(alerts, list):
        raise RuntimeError("Geminiの返事を表の形にできませんでした。")
    return {"rows": rows, "alerts": alerts}


def analyze_documents(api_key: str, documents: list[tuple[str, bytes]]) -> dict:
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
    records = []
    for alert in alerts:
        if not isinstance(alert, dict):
            continue
        severity = str(alert.get("severity", "warning"))
        level = "要確認（矛盾）" if severity == "error" else "注意"
        records.append({"区分": level, "内容": str(alert.get("message", "") or "")})
    return pd.DataFrame(records, columns=["区分", "内容"])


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
    st.write("読み込むファイル: " + "、".join(name for name, _data in documents))
    with st.spinner("PDFを読み、gemini-4-hydrogen に確認しています…"):
        try:
            st.session_state.audit_result = analyze_documents(api_key, documents)
        except Exception as error:
            st.session_state.audit_result = None
            show_failure(error)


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


def render_result(result: dict) -> None:
    rows = rows_to_frame(result["rows"])
    alerts = alerts_to_frame(result["alerts"])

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
    if alerts.empty:
        st.success("書類間の矛盾や、定額振込・共有名義の指摘はありませんでした。")
        return
    for alert in result["alerts"]:
        if not isinstance(alert, dict):
            continue
        message = str(alert.get("message", "") or "").strip()
        if not message:
            continue
        if alert.get("severity") == "error":
            st.error(message)
        else:
            st.warning(message)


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
