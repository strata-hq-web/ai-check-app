"""テスト用の架空PDFを3つ作る。

中身はすべて作り話です。実在の人や土地はありません。
日本語は Mac 標準のヒラギノ角ゴシックで描きます。
"""

from __future__ import annotations

import logging
import unicodedata
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace

logging.getLogger("fontTools").setLevel(logging.ERROR)

OUTPUT_DIR = Path(__file__).resolve().parent / "dummy_pdfs"
FONT_DIR = Path("/System/Library/Fonts")
FICTION_NOTE = "※このPDFは動作テスト用の架空データです。実在の人物・物件・口座ではありません。"
LABEL_FACE = FontFace(emphasis="BOLD", fill_color=(241, 245, 249))
HEADING_FACE = FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=(30, 58, 95))


def find_font(weight: str) -> Path:
    """ヒラギノ角ゴシックの指定ウェイトを探す。Mac は文字の分解形で保存していることがある。"""
    target = unicodedata.normalize("NFC", f"ヒラギノ角ゴシック {weight}.ttc")
    for path in FONT_DIR.glob("*.ttc"):
        if unicodedata.normalize("NFC", path.name) == target:
            return path
    raise FileNotFoundError(f"{target} が {FONT_DIR} にありません。")


def yen(amount: int) -> str:
    return f"{amount:,}円"


class FictionPDF(FPDF):
    def __init__(self) -> None:
        super().__init__(format="A4", unit="mm")
        self.add_font("Hiragino", fname=str(find_font("W3")))
        self.add_font("Hiragino", style="B", fname=str(find_font("W6")))
        self.set_auto_page_break(auto=True, margin=18)
        self.set_margins(14, 14, 14)

    def footer(self) -> None:
        self.set_y(-14)
        self.set_font("Hiragino", size=8)
        self.set_text_color(159, 18, 57)
        self.cell(0, 6, FICTION_NOTE)

    def add_title(self, text: str) -> None:
        self.set_font("Hiragino", "B", 16)
        self.set_text_color(30, 58, 95)
        self.multi_cell(self.epw, 8, text)
        self.ln(1)

    def add_note(self, text: str) -> None:
        self.set_font("Hiragino", size=10)
        self.set_text_color(55, 65, 81)
        self.multi_cell(self.epw, 6, text)
        self.ln(2)

    def add_section(self, text: str) -> None:
        self.ln(2)
        self.set_font("Hiragino", "B", 12)
        self.set_text_color(51, 65, 85)
        self.multi_cell(self.epw, 7, text)
        self.ln(1)

    def add_pairs(self, pairs: list[tuple[str, str]]) -> None:
        self.set_font("Hiragino", size=10)
        self.set_text_color(17, 24, 39)
        self.set_draw_color(203, 213, 225)
        self.set_fill_color(241, 245, 249)
        with self.table(
            width=self.epw,
            col_widths=(42, self.epw - 42),
            line_height=7,
            first_row_as_headings=False,
        ) as table:
            for key, value in pairs:
                row = table.row()
                row.cell(key, style=LABEL_FACE)
                row.cell(value)
        self.ln(1)

    def add_grid(self, rows: list[list[str]], widths: tuple[float, ...]) -> None:
        self.set_font("Hiragino", size=8)
        self.set_text_color(17, 24, 39)
        self.set_draw_color(203, 213, 225)
        with self.table(
            width=self.epw,
            col_widths=widths,
            line_height=6,
            first_row_as_headings=True,
            headings_style=HEADING_FACE,
        ) as table:
            for values in rows:
                row = table.row()
                for column, value in enumerate(values):
                    align = "R" if column >= 2 else "L"
                    row.cell(value, align=align)
        self.ln(2)


def write_touki(path: Path) -> None:
    pdf = FictionPDF()
    pdf.add_page()
    pdf.add_title("不動産登記事項証明書（架空）")
    pdf.add_note("発行者: 東京法務局 世田谷架空出張所    整理番号: KAKU-2026-0001")
    pdf.add_section("表題部（土地の表示）")
    pdf.add_pairs(
        [
            ("所在", "東京都世田谷区架空町1-2-3"),
            ("地番", "1番2"),
            ("地目", "宅地"),
            ("地積", "120.50㎡"),
            ("原因及びその日付", "令和5年4月10日 分筆"),
        ]
    )
    pdf.add_section("権利部（甲区）（所有権に関する事項）")
    pdf.add_pairs(
        [
            ("順位番号", "1"),
            ("登記の目的", "所有権移転"),
            ("受付年月日", "令和8年3月20日 第1234号"),
            ("所有者", "山田太郎"),
            ("持分", "2分の1"),
            ("所有者の住所", "東京都世田谷区架空町1-2-3"),
        ]
    )
    pdf.ln(2)
    pdf.add_pairs(
        [
            ("順位番号", "2"),
            ("登記の目的", "所有権移転"),
            ("受付年月日", "令和8年3月20日 第1235号"),
            ("所有者", "山田花子"),
            ("持分", "2分の1"),
            ("所有者の住所", "東京都世田谷区架空町1-2-3"),
        ]
    )
    pdf.add_note("この証明書はテストアプリ向けに作った見本です。法務局は発行していません。")
    pdf.output(path)


def write_kazei(path: Path) -> None:
    pdf = FictionPDF()
    pdf.add_page()
    pdf.add_title("固定資産税・都市計画税 課税明細書（架空）")
    pdf.add_note("発行者: 世田谷区架空市税事務所    年度: 令和8年度    通知番号: KAKU-TAX-2026-88")
    pdf.add_section("納税義務者")
    pdf.add_pairs(
        [
            ("氏名", "山田太郎"),
            ("住所", "東京都世田谷区架空町1-2-3"),
        ]
    )
    pdf.add_section("土地の課税明細")
    pdf.add_pairs(
        [
            ("所在", "東京都世田谷区架空町1-2-3"),
            ("地番", "1番2"),
            ("地目", "宅地"),
            ("課税地積", "118.00㎡"),
            ("固定資産税評価額", "35,000,000円（3,500万円）"),
            ("課税標準額", "35,000,000円"),
            ("固定資産税額", "490,000円"),
            ("都市計画税額", "105,000円"),
        ]
    )
    pdf.add_note("評価額は架空の数字です。同じ所在の登記事項証明書と見比べるための見本です。")
    pdf.output(path)


def write_bank(path: Path) -> None:
    rows = [["日付", "摘要", "お支払金額", "お預り金額", "差引残高"]]
    balance = 2_450_000
    for month in range(6, 12):
        events = [
            (1, "給与 カブシキガイシャ カクウ", 0, 280_000),
            (10, "ＡＴＭ出金", 20_000, 0),
            (15, "振込 ヤマダ ジロウ", 500_000, 0),
            (28, "電気料金", 8_400, 0),
        ]
        for day, description, paid, received in events:
            balance = balance - paid + received
            rows.append(
                [
                    f"2026-{month:02d}-{day:02d}",
                    description,
                    yen(paid) if paid else "",
                    yen(received) if received else "",
                    yen(balance),
                ]
            )

    pdf = FictionPDF()
    pdf.add_page()
    pdf.add_title("普通預金通帳明細（架空）")
    pdf.add_note("金融機関: 架空信用金庫 本店    期間: 2026年6月1日〜2026年11月30日（直近6ヶ月）")
    pdf.add_pairs(
        [
            ("口座名義", "山田太郎"),
            ("支店", "本店"),
            ("科目", "普通預金"),
            ("口座番号", "1000001"),
            ("期間開始残高", yen(2_450_000)),
        ]
    )
    pdf.add_section("お取引明細")
    usable = pdf.epw
    widths = (28, usable - 28 - 32 * 3, 32, 32, 32)
    pdf.add_grid(rows, widths)
    pdf.add_note("毎月15日の「ヤマダ ジロウ」への振込は、テストで不自然な定額送金に見えるよう入れた架空の履歴です。")
    pdf.output(path)


def main() -> None:
    OUTPUT_DIR.mkdir(exist_ok=True)
    writers = {
        "dummy_touki.pdf": write_touki,
        "dummy_kazei.pdf": write_kazei,
        "dummy_bank.pdf": write_bank,
    }
    for name, writer in writers.items():
        destination = OUTPUT_DIR / name
        writer(destination)
        print(f"作成: {destination} ({destination.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
