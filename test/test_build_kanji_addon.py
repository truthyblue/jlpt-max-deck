from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from build_kanji_addon import (  # noqa: E402
    KanjiAddonBuildError,
    _align_pdf_slots,
    _fill_note,
    _glyph_matches,
    _hun_eum_media,
    _unit_matches,
)
from public_kanji import (  # noqa: E402
    GilbutKanjiSlot,
    PublicKanjiError,
    _normalized_gilbut_meaning,
    corrected_gilbut_meanings,
    gilbut_vector_glyph_png,
)


TEST_LIFECYCLE = {
    "test_contracts": {
        "KanjiAddonTest.test_text_glyph_validation_ignores_presentation_class_names": {
            "protected_contract": (
                "verified skeleton text glyphs accept compact presentation classes while rejecting different or malformed glyph content"
            ),
            "not_subsumed_by": (
                "legacy composite-class fixtures do not exercise the compact markup shipped in current skeletons"
            ),
        },
        "KanjiAddonTest.test_vector_slot_writes_png_media": {
            "protected_contract": (
                "the optional kanji builder writes the 14 PDF outline glyphs as transparent PNG media instead of SVG"
            ),
            "not_subsumed_by": (
                "note counts and transparent CSS classes can pass while the builder still packages hole-filling SVG media"
            ),
        },
        "KanjiAddonTest.test_vector_pdf_hole_remains_transparent_in_png": {
            "protected_contract": (
                "a white counter inside a PDF vector glyph remains transparent in the generated PNG"
            ),
            "not_subsumed_by": (
                "checking the PNG filename and outer alpha cannot detect a black-filled inner counter"
            ),
        },
        "KanjiAddonTest.test_composite_text_glyphs_fill_from_supported_pdfs": {
            "protected_contract": (
                "the optional kanji builder accepts every composite text glyph used by the supported Gilbut PDFs"
            ),
            "not_subsumed_by": (
                "single-class text glyph tests can pass while the builder rejects the composite-class notes beginning at K000036"
            ),
        },
        "KanjiAddonTest.test_misprinted_meaning_is_corrected_exactly_once": {
            "protected_contract": (
                "the builder shows the 훈음 of the book's errata instead of the printed ones, and fails if a corrected kanji stops appearing exactly once or prints another meaning"
            ),
            "not_subsumed_by": (
                "geometry and fill tests copy whatever the PDF prints, so a misprint would reach the learner unchanged"
              ),
          },
        "KanjiAddonTest.test_hun_eum_table_names_every_text_glyph_character": {
            "protected_contract": (
                "the addon's 훈음 table gives vocabulary cards the learner's 일상무따 훈음 for every single, composite, and variant text glyph, keeps the first book entry for a repeated character, and skips image glyphs"
            ),
            "not_subsumed_by": (
                "Meaning-field tests fill kanji notes only and cannot show that vocabulary cards receive any 일상무따 훈음"
            ),
        },
        "KanjiAddonTest.test_pdf_meaning_geometry_preserves_korean_word_boundaries": {
            "protected_contract": (
                "the optional kanji builder uses visible PDF geometry and explicit trailing spaces to keep Korean words joined across fragmented text and wrapped lines"
            ),
            "not_subsumed_by": (
                "note counts and nonempty meanings can pass while invisible PDF text fragments insert spaces inside Korean words"
            ),
        },
    }
}


class FakeNote(dict[str, str]):
    pass


def _write_vector_hole_pdf(path: Path) -> None:
    stream = b"0 0 0 rg\n20 20 60 60 re\n30 30 40 40 re\nf*\n"
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] "
            b"/Resources << >> /Contents 4 0 R >>"
        ),
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n"
        + stream
        + b"endstream",
    )
    payload = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, body in enumerate(objects, start=1):
        offsets.append(len(payload))
        payload.extend(f"{number} 0 obj\n".encode("ascii"))
        payload.extend(body)
        payload.extend(b"\nendobj\n")
    xref = len(payload)
    payload.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    payload.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        payload.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    payload.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n"
        ).encode("ascii")
    )
    path.write_bytes(payload)


class KanjiAddonTest(unittest.TestCase):
    @staticmethod
    def _slot(sequence: int, label: str) -> GilbutKanjiSlot:
        return GilbutKanjiSlot(
            sequence=sequence,
            source_id="ilsang-muutta-upper",
            source_sha256="0" * 64,
            volume_code="upper",
            page=1,
            row=1,
            column=1,
            source_label=label,
            glyph_kind="text",
            glyph_text="一",
            glyph_bbox=(0.0, 0.0, 1.0, 1.0),
            meaning="하나 일",
        )

    def test_pdf_slots_align_by_unit_when_printed_order_differs(self) -> None:
        notes = [
            FakeNote(SortKey="K000257", Volume="상권", Unit="252"),
            FakeNote(
                SortKey="K000258",
                Volume="상권",
                Unit="252.5 추가자 6",
            ),
        ]
        slots = [self._slot(257, "추가자6"), self._slot(258, "0252")]
        aligned = _align_pdf_slots(notes, slots)
        self.assertEqual(
            [slot.source_label for slot in aligned],
            ["0252", "추가자6"],
        )

    def test_glyph_equivalence_accepts_printed_traditional_form(self) -> None:
        self.assertTrue(_glyph_matches("戶", "戸"))
        self.assertFalse(_glyph_matches("戶", "口"))

    def test_additional_unit_spacing_is_normalized(self) -> None:
        self.assertTrue(_unit_matches("추가자 6", "추가자6"))
        self.assertFalse(_unit_matches("추가자 6", "추가자7"))

    def test_numeric_unit_ignores_pdf_zero_padding(self) -> None:
        self.assertTrue(_unit_matches("1", "0001"))
        self.assertFalse(_unit_matches("1", "0002"))

    def test_text_slot_fills_only_meaning(self) -> None:
        note = FakeNote(
            SortKey="K000001",
            Volume="상권",
            Unit="0001",
            Meaning="",
            GlyphHTML='<span class="kanji-card-glyph" lang="ja">一</span>',
        )
        slot = GilbutKanjiSlot(
            sequence=1,
            source_id="ilsang-muutta-upper",
            source_sha256="0" * 64,
            volume_code="upper",
            page=1,
            row=1,
            column=1,
            source_label="0001",
            glyph_kind="text",
            glyph_text="一",
            glyph_bbox=(0.0, 0.0, 1.0, 1.0),
            meaning="하나 일",
        )
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(
                _fill_note(
                    note,
                    slot,
                    source_paths={},
                    media_root=Path(directory),
                )
            )
        self.assertEqual(note["Meaning"], "하나 일")

    def test_text_glyph_validation_ignores_presentation_class_names(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            for classes in ("kanji-card-glyph", "_jfixture", "_jfirst _jsecond", ""):
                attribute = f' class="{classes}"' if classes else ""
                for glyph, valid in (
                    ("一", True), ("&#19968;", True),
                    ("二", False), ("<b>一</b>", False),
                ):
                    with self.subTest(classes=classes, glyph=glyph):
                        markup = f'<span{attribute} lang="ja">{glyph}</span>'
                        note = FakeNote(
                            SortKey="K000001", Volume="상권", Unit="1",
                            Meaning="", GlyphHTML=markup,
                        )
                        if valid:
                            self.assertIsNone(
                                _fill_note(
                                    note, self._slot(1, "1"), source_paths={},
                                    media_root=Path(directory),
                                )
                            )
                            self.assertEqual(note["Meaning"], "하나 일")
                        else:
                            with self.assertRaisesRegex(
                                KanjiAddonBuildError, "kanji text glyph changed"
                            ):
                                _fill_note(
                                    note, self._slot(1, "1"), source_paths={},
                                    media_root=Path(directory),
                                )
                            self.assertEqual(note["Meaning"], "")
                        self.assertEqual(note["GlyphHTML"], markup)

    def test_hun_eum_table_names_every_text_glyph_character(self) -> None:
        glyphs = (
            '<span class="kanji-card-glyph" lang="ja">木</span>',
            '<span class="_j0" lang="ja">竜/龍</span>',
            '<span class="_j0" lang="ja"><span class="_j1">剥</span>'
            '<span class="_j2"><span class="_j3" lang="ko">함께 익힐 글자</span>'
            '剝</span></span>',
            '<img class="kanji-glyph-image" src="jlpt-public-kanji-x.png" alt="">',
            '<span class="kanji-card-glyph" lang="ja">木</span>',
        )
        meanings = ("나무 목", "용 룡", "벗길 박", "그림 자형", "다른 뜻")
        notes = [FakeNote(GlyphHTML=glyph) for glyph in glyphs]
        slots = [
            GilbutKanjiSlot(
                sequence=index,
                source_id="ilsang-muutta-upper",
                source_sha256="0" * 64,
                volume_code="upper",
                page=1,
                row=1,
                column=1,
                source_label=str(index),
                glyph_kind="text",
                glyph_text="",
                glyph_bbox=(0.0, 0.0, 1.0, 1.0),
                meaning=meaning,
            )
            for index, meaning in enumerate(meanings, start=1)
        ]
        self.assertEqual(
            json.loads(_hun_eum_media(notes, slots)),
            {
                "schema_version": 1,
                "hun_eum": {
                    "木": "나무 목",
                    "竜": "용 룡",
                    "龍": "용 룡",
                    "剥": "벗길 박",
                    "剝": "벗길 박",
                },
            },
        )

    def test_composite_text_glyphs_fill_from_supported_pdfs(self) -> None:
        glyphs = (
            "艹/䒑",
            "兎(兔)",
            "巴/巳",
            "术/朮",
            "遡/溯",
            "杯/盃",
            "襟/衿",
            "剥/剝",
            "竜/龍",
            "籠/篭",
            "掴/摑",
            "夾/夹",
            "峰/峯",
        )
        with tempfile.TemporaryDirectory() as directory:
            for sequence, glyph in enumerate(glyphs, start=1):
                with self.subTest(glyph=glyph):
                    note = FakeNote(
                        SortKey=f"K{sequence:06d}",
                        Volume="상권",
                        Unit=str(sequence),
                        Meaning="",
                        GlyphHTML=(
                            '<span class="kanji-card-glyph '
                            f'kanji-card-glyph-composite" lang="ja">{glyph}</span>'
                        ),
                    )
                    slot = GilbutKanjiSlot(
                        sequence=sequence,
                        source_id="ilsang-muutta-upper",
                        source_sha256="0" * 64,
                        volume_code="upper",
                        page=1,
                        row=1,
                        column=1,
                        source_label=str(sequence),
                        glyph_kind="text",
                        glyph_text=glyph,
                        glyph_bbox=(0.0, 0.0, 1.0, 1.0),
                        meaning="복합 자형",
                    )
                    self.assertIsNone(
                        _fill_note(
                            note,
                            slot,
                            source_paths={},
                            media_root=Path(directory),
                        )
                    )
                    self.assertEqual(note["Meaning"], "복합 자형")
                    primary, alternate = glyph[0], glyph[2]
                    for shown_alternate in (alternate, "口"):
                        note["Meaning"] = ""
                        note["GlyphHTML"] = (
                            '<span class="kanji-glyph-variants" lang="ja">'
                            f'<span class="kanji-card-glyph">{primary}</span>'
                            '<span class="kanji-glyph-alternatives">'
                            '<span class="kanji-glyph-alternative-label" lang="ko">함께 익힐 글자</span>'
                            f'{shown_alternate}</span></span>'
                        )
                        for index, css_class in enumerate((
                            "kanji-glyph-variants", "kanji-card-glyph",
                            "kanji-glyph-alternatives", "kanji-glyph-alternative-label",
                        )):
                            note["GlyphHTML"] = note["GlyphHTML"].replace(css_class, f"_j{index}")
                        if shown_alternate == alternate:
                            self.assertIsNone(_fill_note(
                                note, slot, source_paths={}, media_root=Path(directory),
                            ))
                            self.assertEqual(note["Meaning"], "복합 자형")
                        else:
                            with self.assertRaisesRegex(KanjiAddonBuildError, "kanji text glyph changed"):
                                _fill_note(note, slot, source_paths={}, media_root=Path(directory))

    def test_pdf_meaning_geometry_preserves_korean_word_boundaries(self) -> None:
        same_line = [
            {"text": "속", "x0": 0.0, "x1": 5.8, "top": 0.0},
            {"text": " ", "x0": 0.3, "x1": 2.5, "top": 0.0},
            {"text": "마", "x0": 5.5, "x1": 11.3, "top": 0.0},
            {"text": "음", "x0": 11.0, "x1": 16.8, "top": 0.0},
            {"text": " ", "x0": 16.5, "x1": 18.7, "top": 0.0},
            {"text": "충", "x0": 18.4, "x1": 24.2, "top": 0.0},
        ]
        wrapped_word = [
            {"text": "더듬", "x0": 42.0, "x1": 53.0, "top": 0.0},
            {"text": "어", "x0": 0.0, "x1": 5.8, "top": 8.0},
            {"text": "찾을", "x0": 7.4, "x1": 18.8, "top": 8.0},
            {"text": "색", "x0": 20.4, "x1": 26.2, "top": 8.0},
        ]
        wrapped_words = [
            {"text": "두", "x0": 0.0, "x1": 5.8, "top": 0.0},
            {"text": "선이", "x0": 7.4, "x1": 18.8, "top": 0.0},
            {"text": " ", "x0": 20.4, "x1": 22.6, "top": 0.0},
            {"text": "교차할", "x0": 0.0, "x1": 17.0, "top": 8.0},
            {"text": "각", "x0": 18.6, "x1": 24.4, "top": 8.0},
        ]
        numbered_senses = [
            {"text": "①", "x0": 0.0, "x1": 6.4, "top": 0.0},
            {"text": "첫째", "x0": 8.0, "x1": 19.4, "top": 0.0},
            {"text": "②", "x0": 19.1, "x1": 25.5, "top": 0.0},
            {"text": "둘째", "x0": 27.1, "x1": 38.5, "top": 0.0},
        ]

        self.assertEqual(_normalized_gilbut_meaning(same_line), "속마음 충")
        self.assertEqual(_normalized_gilbut_meaning(wrapped_word), "더듬어 찾을 색")
        self.assertEqual(_normalized_gilbut_meaning(wrapped_words), "두 선이 교차할 각")
        self.assertEqual(_normalized_gilbut_meaning(numbered_senses), "① 첫째 ② 둘째")

    def test_misprinted_meaning_is_corrected_exactly_once(self) -> None:
        def slot(sequence: int, glyph: str, meaning: str) -> GilbutKanjiSlot:
            return GilbutKanjiSlot(
                sequence=sequence,
                source_id="ilsang-muutta-lower",
                source_sha256="0" * 64,
                volume_code="lower",
                page=1,
                row=1,
                column=sequence,
                source_label=str(sequence),
                glyph_kind="text",
                glyph_text=glyph,
                glyph_bbox=(0.0, 0.0, 1.0, 1.0),
                meaning=meaning,
            )

        printed = [
            slot(1, "妊", "임신할 임"),
            slot(2, "娠", "임신할 임"),
            slot(3, "阜", "① 언덕 부 ② 고을 부"),
            slot(4, "虜", "사로잡을 포·포로 포"),
            slot(5, "邪", "간사할 사·사이할 사"),
        ]
        corrected = corrected_gilbut_meanings(printed)
        self.assertEqual(
            [item.meaning for item in corrected],
            [
                "임신할 임",
                "임신할 신",
                "① 언덕 부 ② 고을 읍",
                "사로잡을 로·포로 로",
                "간사할 사·사악할 사",
            ],
        )
        self.assertEqual(corrected_gilbut_meanings(corrected), corrected)
        for changed in (
            [item for item in printed if item.glyph_text != "娠"],
            [*printed, printed[1]],
            [*printed[:1], slot(2, "娠", "임신할 진"), *printed[2:]],
        ):
            with self.assertRaisesRegex(PublicKanjiError, "娠"):
                corrected_gilbut_meanings(changed)

    def test_vector_slot_writes_png_media(self) -> None:
        note = FakeNote(
            SortKey="K000432",
            Volume="상권",
            Unit="0432",
            Meaning="",
            GlyphHTML="",
        )
        slot = GilbutKanjiSlot(
            sequence=432,
            source_id="ilsang-muutta-upper",
            source_sha256="0" * 64,
            volume_code="upper",
            page=1,
            row=1,
            column=1,
            source_label="0432",
            glyph_kind="vector",
            glyph_text="",
            glyph_bbox=(0.0, 0.0, 1.0, 1.0),
            meaning="크게 보일 관",
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "upper.pdf"
            source.write_bytes(b"fixture")
            with patch(
                "build_kanji_addon.gilbut_vector_glyph_png",
                return_value=b"\x89PNG\r\n\x1a\nfixture",
            ):
                media_record = _fill_note(
                    note,
                    slot,
                    source_paths={"ilsang-muutta-upper": source},
                    media_root=root,
                )
        self.assertIsNotNone(media_record)
        assert media_record is not None
        self.assertTrue(media_record[0].endswith(".png"))
        self.assertFalse(media_record[0].endswith(".svg"))
        self.assertIn(
            'class="kanji-glyph-image kanji-glyph-transparent"',
            note["GlyphHTML"],
        )
        self.assertTrue(note["GlyphHTML"].endswith('alt="원본 한자 자형">'))
        self.assertEqual(note["Meaning"], "크게 보일 관")

    def test_vector_pdf_hole_remains_transparent_in_png(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "vector-hole.pdf"
            _write_vector_hole_pdf(source)
            slot = GilbutKanjiSlot(
                sequence=1,
                source_id="fixture",
                source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                volume_code="upper",
                page=1,
                row=1,
                column=1,
                source_label="0001",
                glyph_kind="vector",
                glyph_text="",
                glyph_bbox=(20.0, 20.0, 80.0, 80.0),
                meaning="fixture",
            )
            payload = gilbut_vector_glyph_png(source, slot)

        with Image.open(BytesIO(payload)) as image:
            image.load()
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.mode, "RGBA")
            alpha = image.getchannel("A")
            self.assertEqual(alpha.getpixel((0, 0)), 0)
            self.assertEqual(
                alpha.getpixel((image.width // 2, image.height // 2)),
                0,
            )
            self.assertEqual(alpha.getextrema()[1], 255)
            self.assertEqual(set(alpha.get_flattened_data()), {0, 255})

    def test_prepopulated_meaning_is_rejected(self) -> None:
        note = FakeNote(
            SortKey="K000001",
            Volume="상권",
            Unit="0001",
            Meaning="출판사 뜻",
            GlyphHTML='<span class="kanji-card-glyph" lang="ja">一</span>',
        )
        slot = GilbutKanjiSlot(
            sequence=1,
            source_id="ilsang-muutta-upper",
            source_sha256="0" * 64,
            volume_code="upper",
            page=1,
            row=1,
            column=1,
            source_label="0001",
            glyph_kind="text",
            glyph_text="一",
            glyph_bbox=(0.0, 0.0, 1.0, 1.0),
            meaning="하나 일",
        )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(KanjiAddonBuildError):
                _fill_note(
                    note,
                    slot,
                    source_paths={},
                    media_root=Path(directory),
                )


if __name__ == "__main__":
    unittest.main()
