"""Tests for the ruankao essay structure rule engine (pure functions).

All offset assertions use Python str slicing, which is the code point 口径
the engine promises (ADR-021): full_text[s:e] == 段文本, char_count == e-s.
"""

import pytest

from open_notebook.domain.ruankao_essay_structure import (
    ABSTRACT_LEN,
    ARG_GROUPS,
    PREFILTER_LEN_WINDOW,
    TOTAL_HARD_GATE,
    TOTAL_LEN,
    detect_essay_structure,
    is_ruankao_essay,
)

_FILLER = (
    "本文围绕系统项目管理与实践展开论述，覆盖立项计划执行监控收尾过程组的关键要点。"
)


def _para(target_len: int, prefix: str = "") -> str:
    body = prefix + _FILLER
    while len(body) < target_len:
        body += _FILLER
    return body[:target_len]


def _build_essay(
    n_args: int = 3,
    arg_len: int = 450,
    abstract_len: int = 250,
    background_len: int = 420,
    q2_len: int = 200,
    closing_len: int = 380,
    with_q2: bool = True,
    seq_words: tuple = ("首先", "其次", "再次", "最后"),
) -> str:
    assert abstract_len >= 40
    abstract = "【摘要】" + _para(abstract_len - 20) + "关键词：进度；成本"
    abstract = abstract[:abstract_len]
    paragraphs = [abstract]
    if background_len:
        paragraphs.append(_para(background_len, prefix="针对第一问，"))
    if with_q2:
        paragraphs.append(_para(q2_len, prefix="关于第二问的实践，"))
    for i in range(n_args):
        word = (
            seq_words[i % len(seq_words)] if i < 4 else f"第{'五六七八九十'[i - 4]}、"
        )
        paragraphs.append(_para(arg_len, prefix=word + "，"))
    paragraphs.append(_para(closing_len, prefix="综上所述，"))
    return "\n".join(paragraphs)


class TestDetection:
    def test_real_structure_essay_detected_with_exact_offsets(self):
        text = _build_essay(n_args=3)
        result = detect_essay_structure(text)
        assert result.is_essay is True
        assert [s.type for s in result.sections] == [
            "abstract",
            "background",
            "q2",
            "arg1",
            "arg2",
            "arg3",
            "closing",
        ]
        # 字符级边界：每段切片重切回原文，缝隙只含空白
        prev_end = 0
        for sec in result.sections:
            assert sec.char_count == sec.end_offset - sec.start_offset
            assert text[sec.start_offset : sec.end_offset].strip()
            gap = text[prev_end : sec.start_offset]
            assert gap == "" or gap.isspace()
            prev_end = sec.end_offset
        assert prev_end <= len(text)
        # 重组：删掉段间空白后逐段拼接等于全文去空白
        joined = "".join(text[s.start_offset : s.end_offset] for s in result.sections)
        assert joined == "".join(text.split())

    def test_abstract_and_closing_paragraph_texts_slice_back(self):
        text = _build_essay()
        result = detect_essay_structure(text)
        by_type = {s.type: s for s in result.sections}
        abstract = text[
            by_type["abstract"].start_offset : by_type["abstract"].end_offset
        ]
        assert abstract.startswith("【摘要】")
        assert "关键词" in abstract
        closing = text[by_type["closing"].start_offset : by_type["closing"].end_offset]
        assert closing.startswith("综上所述")
        q2 = text[by_type["q2"].start_offset : by_type["q2"].end_offset]
        assert q2.startswith("关于第二问")

    def test_plain_article_not_essay(self):
        text = "\n".join(_para(400) for _ in range(6))
        assert is_ruankao_essay(text) is False

    @pytest.mark.parametrize("text", ["", "   \n \t ", "\n\n"])
    def test_blank_text_rejected(self, text):
        result = detect_essay_structure(text)
        assert result.is_essay is False
        assert result.sections == []

    def test_missing_abstract_hard_veto(self):
        # 首段无摘要头、也无关键词，其余结构齐全
        text = _build_essay()
        no_abstract = _para(300) + "\n" + text.split("\n", 1)[1]
        assert is_ruankao_essay(no_abstract) is False

    def test_abstract_without_header_needs_keywords(self):
        text = _build_essay()
        lines = text.split("\n")
        lines[0] = _para(250)  # 头无「摘要」也无关键词
        assert is_ruankao_essay("\n".join(lines)) is False

    def test_hard_gate_bounds(self):
        short = _build_essay(
            arg_len=90, background_len=90, closing_len=90, abstract_len=210, q2_len=90
        )
        assert sum(len(line) for line in short.split("\n")) < TOTAL_HARD_GATE[0]
        assert is_ruankao_essay(short) is False
        # 摘要成立但总长超硬门上限（>4200）也否决
        long_text = _build_essay(n_args=5, arg_len=850)
        assert len("".join(long_text.split())) > TOTAL_HARD_GATE[1]
        assert is_ruankao_essay(long_text) is False


class TestArgumentGroups:
    @pytest.mark.parametrize("n_args,expected", [(2, 2), (3, 3), (4, 4)])
    def test_argument_group_counts(self, n_args, expected):
        text = _build_essay(n_args=n_args)
        result = detect_essay_structure(text)
        assert result.is_essay is True
        args = [s.type for s in result.sections if s.type.startswith("arg")]
        assert args == [f"arg{i + 1}" for i in range(expected)]
        assert ARG_GROUPS[0] <= expected <= ARG_GROUPS[1]

    def test_five_groups_merge_into_four(self):
        text = _build_essay(n_args=5)
        result = detect_essay_structure(text)
        args = [s for s in result.sections if s.type.startswith("arg")]
        assert [s.type for s in args] == ["arg1", "arg2", "arg3", "arg4"]
        # 第 5 组并进 arg4：arg4 覆盖最后两个论点段
        arg4 = args[-1]
        tail = text[arg4.start_offset : arg4.end_offset]
        assert "第五、" in tail or "最后" in tail

    def test_paragraph_without_seq_word_joins_previous_group(self):
        paragraphs = _build_essay(n_args=2).split("\n")
        paragraphs.insert(4, _para(300))  # 无序列词的续段并入 arg1
        text = "\n".join(paragraphs)
        result = detect_essay_structure(text)
        assert result.is_essay is True
        args = [s for s in result.sections if s.type.startswith("arg")]
        assert [s.type for s in args] == ["arg1", "arg2"]

    def test_unmarked_middle_split_by_length_when_long(self):
        # 论点段全部无序列词且总长 >= 700：按长度近似均分，仍可识别
        paragraphs = [
            _para(250, prefix="【摘要】") + "关键词：进度",
            _para(400, prefix="针对第一问，"),
            _para(200, prefix="关于第二问的实践，"),
            _para(400),
            _para(400),
            _para(380, prefix="综上所述，"),
        ]
        result = detect_essay_structure("\n".join(paragraphs))
        assert result.is_essay is True
        args = [s.type for s in result.sections if s.type.startswith("arg")]
        assert len(args) >= 2
        assert result.overall_confidence < 0.95  # 近似分组有罚项

    def test_unmarked_middle_short_is_rejected(self):
        paragraphs = [
            _para(250, prefix="【摘要】") + "关键词：进度",
            _para(400, prefix="针对第一问，"),
            _para(200, prefix="关于第二问的实践，"),
            _para(300),
            _para(380, prefix="综上所述，"),
        ]
        result = detect_essay_structure("\n".join(paragraphs))
        assert result.is_essay is False


class TestConfidence:
    def test_overlength_essay_detected_with_lower_confidence(self):
        standard = detect_essay_structure(_build_essay(arg_len=450))
        long_essay = _build_essay(arg_len=750, background_len=600)
        total = sum(len(line) for line in long_essay.split("\n"))
        assert TOTAL_LEN[1] < total <= TOTAL_HARD_GATE[1]
        long_result = detect_essay_structure(long_essay)
        assert long_result.is_essay is True
        assert long_result.overall_confidence < standard.overall_confidence

    def test_abstract_length_out_of_window_lowers_section_confidence(self):
        text = _build_essay(abstract_len=150)
        assert len(text.split("\n")[0]) < ABSTRACT_LEN[0]
        result = detect_essay_structure(text)
        abstract = next(s for s in result.sections if s.type == "abstract")
        assert abstract.confidence == pytest.approx(0.7)

    def test_missing_q2_marker_penalized(self):
        # 真实范文几乎不显式标「第二问」，q2 缺失是常态：轻罚（0.1）
        text = _build_essay(with_q2=False)
        result = detect_essay_structure(text)
        assert result.is_essay is True
        assert "q2" not in [s.type for s in result.sections]
        assert result.overall_confidence <= 0.9


class TestCodePointOffsets:
    def test_offsets_are_code_points_with_emoji(self):
        emoji_note = "📝📌"
        paragraphs = [
            "【摘要】" + emoji_note + _para(240) + "关键词：进度",
            _para(420, prefix="针对第一问，"),
            _para(200, prefix="关于第二问的实践，"),
            _para(450, prefix="首先，") + emoji_note,
            _para(450, prefix="其次，"),
            _para(380, prefix="综上所述，"),
        ]
        text = "\n".join(paragraphs)
        result = detect_essay_structure(text)
        assert result.is_essay is True
        by_type = {s.type: s for s in result.sections}
        abstract_text = text[
            by_type["abstract"].start_offset : by_type["abstract"].end_offset
        ]
        assert emoji_note in abstract_text
        # code point 口径：emoji 各占 1 个下标位（UTF-16 下会是 2）
        assert by_type["abstract"].char_count == len(abstract_text)
        arg1 = text[by_type["arg1"].start_offset : by_type["arg1"].end_offset]
        assert arg1.endswith(emoji_note)

    def test_header_only_abstract_line_joins_second_paragraph(self):
        paragraphs = [
            "【摘要】",
            _para(240) + "关键词：进度",
            _para(420, prefix="针对第一问，"),
            _para(200, prefix="关于第二问的实践，"),
            _para(450, prefix="首先，"),
            _para(450, prefix="其次，"),
            _para(380, prefix="综上所述，"),
        ]
        text = "\n".join(paragraphs)
        result = detect_essay_structure(text)
        assert result.is_essay is True
        abstract = next(s for s in result.sections if s.type == "abstract")
        sliced = text[abstract.start_offset : abstract.end_offset]
        assert sliced.startswith("【摘要】")
        assert "关键词" in sliced  # 与第二段合并


class TestPrefilterWindow:
    def test_prefilter_window_is_superset_of_hard_gate(self):
        assert PREFILTER_LEN_WINDOW[0] <= TOTAL_HARD_GATE[0]
        assert PREFILTER_LEN_WINDOW[1] >= TOTAL_HARD_GATE[1] * 3  # UTF-8 上界


class TestMarkdownCorpus:
    """真实语料形态：# 标题行、**摘要:** 加粗记号、一/二/三、中文数字
    论点小标题、U+200D 零宽字符充当的"空行"（希赛/芝士架构 md 范文实测）。"""

    def _md_essay(self) -> str:
        lines = [
            "# 论基于架构的软件设计方法（ABSD）的应用",
            "**摘要:**  " + _para(250) + "关键词：ABSD；构件",
            "‍",
            _para(230, prefix="近年来，"),
            _para(260, prefix="2020年1月，"),
            _para(300, prefix="基于架构的软件设计方法将软件开发划分为"),
            "一、架构需求阶段",
            _para(420),
            "二、架构设计阶段",
            _para(430),
            "三、架构实现阶段",
            _para(440),
            _para(200, prefix="统一收单平台项目历时9个月，"),
            _para(220, prefix="通过这次项目的实施，"),
            "‍",
        ]
        return "\n".join(lines)

    def test_md_corpus_detected_as_essay(self):
        text = self._md_essay()
        result = detect_essay_structure(text)
        assert result.is_essay is True, f"overall={result.overall_confidence}"
        assert [s.type for s in result.sections] == [
            "abstract",
            "background",
            "arg1",
            "arg2",
            "arg3",
            "closing",
        ]

    def test_md_corpus_offsets_reconstruct_and_gaps_allow_zero_width(self):
        text = self._md_essay()
        result = detect_essay_structure(text)
        assert result.is_essay is True
        zw = "\u200b\u200c\u200d\ufeff"
        prev_end = 0
        for sec in result.sections:
            assert sec.char_count == sec.end_offset - sec.start_offset
            sliced = text[sec.start_offset : sec.end_offset]
            assert sliced.strip()
            gap = text[prev_end : sec.start_offset]
            assert gap == "" or all(c.isspace() or c in zw for c in gap)
            prev_end = sec.end_offset
        # 标题行并入摘要段组；**摘要:** 记号不阻断识别
        abstract = result.sections[0]
        assert text[abstract.start_offset : abstract.end_offset].startswith("# 论")
        assert 0.5 <= result.overall_confidence < 1.0  # q2 缺失+结尾弱有罚项

    def test_zw_only_line_is_never_picked_as_closing(self):
        # 零宽字符行混在结尾之后：不得被当作 closing 段
        text = self._md_essay() + "‍\n‍"
        result = detect_essay_structure(text)
        assert result.is_essay is True
        closing = result.sections[-1]
        assert "通过这次项目的实施" in text[closing.start_offset : closing.end_offset]

    def test_plain_text_without_abstract_still_rejected(self):
        # md 装饰不应让非论文文本蒙混过关
        text = "# 随手笔记\n**摘要:**  只有一句话\n" + _para(1200)
        assert detect_essay_structure(text).is_essay is False
