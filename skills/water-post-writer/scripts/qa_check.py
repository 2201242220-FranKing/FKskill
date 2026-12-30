#!/usr/bin/env python3
"""
Automated QA validator (v1.1.0) for 豚说校园论坛《表白墙水贴库》.
Validates 10-column schema (including J: 论坛标签 with new 12-tag taxonomy),
format redlines, 8-category quota, oral style metrics,
anti-clumping rules, circadian alignment, and full-history deduplication.
"""

import argparse
import csv
import difflib
import re
import statistics
import sys
from collections import Counter

TARGET_QUOTA = {
    "生活": 10,
    "其他": 10,
    "吐槽": 8,
    "学习": 6,
    "情感": 5,
    "找搭子": 3,
    "抽象": 3,
    "影视": 2,
}

VALID_FORUM_TAGS = {
    "二手闲置",
    "失物招领",
    "拼车拼单",
    "问答求助",
    "学习交流",
    "校园生活",
    "吐槽树洞",
    "交友搭子",
    "社团活动",
    "游戏动漫",
    "兼职实习",
    "宣传推广",
}

FORBIDDEN_WATER_TAGS = {"宣传推广", "失物招领", "二手闲置"}

FORBIDDEN_CITIES_SCHOOLS = [
    "北京", "上海", "广州", "深圳", "杭州", "南京", "武汉", "成都", "重庆",
    "合肥", "济南", "青岛", "长沙", "西安", "苏州", "天津", "郑州", "厦门",
    "浙工大", "浙科", "浙外", "浙师", "合工大", "安审", "安外", "安艺",
    "安中医", "齐师", "齐工大", "山财", "山传", "山旅", "小和山", "清华", "北大",
]

TOPIC_GROUPS = {
    "跨年元旦": ["跨年", "元旦", "2027", "烟花", "倒数", "新年"],
    "期末考试": ["期末", "考场", "考试", "复习", "挂科", "捞", "微积分", "高数", "查分", "教务", "论文", "查重"],
    "寒假回家": ["寒假", "回家", "行李箱", "放假", "过年", "春运", "车票"],
    "宿舍室友": ["宿舍", "寝室", "室友", "床帘", "上铺", "下铺"],
    "外卖食堂": ["外卖", "食堂", "骑手", "干饭", "泡面", "夜宵"],
    "洗澡洗头": ["洗澡", "洗头", "热水器", "吹风机", "浴巾"],
    "穿衣保暖": ["羽绒服", "毛衣", "棉服", "打底", "秋裤", "鞋垫", "小白鞋", "保暖"],
    "游戏开黑": ["王者", "瓦罗兰特", "铲子", "金铲铲", "三角洲", "云顶", "联机", "开黑", "双人成行"],
}

MORNING_BANNED = ["夜宵", "泡面", "洗澡", "睡前", "半夜", "深夜", "凌晨", "失眠", "熬夜"]
LATE_NIGHT_BANNED = ["早八", "早起", "早课", "早餐", "早饭"]

EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F900-\U0001F9FF]"
)


def norm_date(s: str) -> str:
    s = s.strip()
    m = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return s


def parse_hm(s: str):
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s.strip())
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def detect_topics(text: str):
    found = set()
    for name, kws in TOPIC_GROUPS.items():
        if any(kw in text for kw in kws):
            found.add(name)
    return found


def load_tsv(path: str, skip_header: bool):
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f, delimiter="\t")
        for idx, r in enumerate(reader):
            if idx == 0 and skip_header:
                continue
            if not any(c.strip() for c in r):
                continue
            r = r + [""] * max(0, 10 - len(r))
            rows.append(r[:10])
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--history", required=True, help="Existing full Feishu Sheet1 TSV (with header)")
    ap.add_argument("--draft", required=True, help="New draft 10-column TSV (no header)")
    ap.add_argument("--target-date", required=True, help="Target publish date YYYY-MM-DD")
    ap.add_argument("--expected-total", type=int, default=47, help="Expected total rows for target-date (existing + draft)")
    ap.add_argument("--fuzzy-threshold", type=float, default=0.65)
    args = ap.parse_args()

    history = load_tsv(args.history, skip_header=True)
    draft = load_tsv(args.draft, skip_header=False)
    target_date = norm_date(args.target_date)

    errors = []
    warnings = []

    if not draft:
        print("FAIL: draft file is empty")
        sys.exit(1)

    # 1. History index & existing rows for target_date
    hist_seqs = [int(r[1]) for r in history if r[1].strip().isdigit()]
    max_seq = max(hist_seqs) if hist_seqs else 0
    hist_contents = [r[3].strip() for r in history if r[3].strip()]
    hist_set = set(hist_contents)

    existing_same_day = [r for r in history if norm_date(r[6]) == target_date]
    prev_row = existing_same_day[-1] if existing_same_day else (history[-1] if history else None)

    # 2. Sequence continuity & 10-column format checks
    expected_seq = max_seq + 1
    draft_contents = []
    lengths = []
    end_punct_count = 0
    end_qmark_count = 0
    emoji_rows = 0
    tag_counts = Counter()

    for i, r in enumerate(draft, start=1):
        a_date, b_seq, c_type, d_text, e_up, f_sch, g_date, h_time, i_note, j_tag = r
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", a_date.strip()):
            errors.append(f"Row {i}: A(时间) must be YYYY-MM-DD, got {a_date!r}")
        if not b_seq.strip().isdigit() or int(b_seq.strip()) != expected_seq:
            errors.append(f"Row {i}: B(序号) expected {expected_seq}, got {b_seq!r}")
        expected_seq += 1

        if c_type.strip() not in TARGET_QUOTA:
            errors.append(f"Row {i} (#{b_seq}): invalid C(类型) {c_type!r}")
        if e_up.strip():
            errors.append(f"Row {i} (#{b_seq}): E(上传日期) must be empty for new draft, got {e_up!r}")
        if f_sch.strip():
            warnings.append(f"Row {i} (#{b_seq}): F(学校) is non-empty ({f_sch!r})")
        if norm_date(g_date) != target_date:
            errors.append(f"Row {i} (#{b_seq}): G(预计发布日期) expected {target_date}, got {g_date!r}")

        mins = parse_hm(h_time)
        if mins is None:
            errors.append(f"Row {i} (#{b_seq}): H(预计发布时间) must be HH:MM, got {h_time!r}")

        # Forum tag checks (J column)
        tag = j_tag.strip()
        if not tag:
            errors.append(f"Row {i} (#{b_seq}): J(论坛标签) is empty")
        elif tag not in VALID_FORUM_TAGS:
            errors.append(f"Row {i} (#{b_seq}): invalid J(论坛标签) {tag!r}; must be one of {sorted(VALID_FORUM_TAGS)}")
        elif tag in FORBIDDEN_WATER_TAGS:
            errors.append(f"Row {i} (#{b_seq}): J(论坛标签) {tag!r} is forbidden for general water posts")
        else:
            tag_counts[tag] += 1

        # Content redlines
        if "\n" in d_text or "\r" in d_text:
            errors.append(f"Row {i} (#{b_seq}): newline found in D(内容)")
        if any(q in d_text for q in ['"', "'", "“", "”", "‘", "’"]):
            errors.append(f"Row {i} (#{b_seq}): quote character found in D(内容): {d_text}")

        text = d_text.strip()
        if not (10 <= len(text) <= 50):
            errors.append(f"Row {i} (#{b_seq}): length {len(text)} out of [10,50]: {text}")
        lengths.append(len(text))

        for kw in FORBIDDEN_CITIES_SCHOOLS:
            if kw in text:
                errors.append(f"Row {i} (#{b_seq}): forbidden location/school keyword {kw!r}: {text}")

        if text and text[-1] in "。！!.,，;；":
            end_punct_count += 1
        if text and text[-1] in "？?":
            end_qmark_count += 1
        if EMOJI_RE.search(text):
            emoji_rows += 1

        # Circadian checks
        if mins is not None:
            if 8 * 60 <= mins < 11 * 60 + 30:
                hit = [w for w in MORNING_BANNED if w in text]
                if hit:
                    errors.append(f"Row {i} (#{b_seq} {h_time}): morning circadian violation {hit}: {text}")
            if mins >= 21 * 60:
                hit = [w for w in LATE_NIGHT_BANNED if w in text]
                if hit:
                    errors.append(f"Row {i} (#{b_seq} {h_time}): late-night circadian violation {hit}: {text}")

        # Exact + fuzzy dedup against full history
        if text in hist_set:
            errors.append(f"Row {i} (#{b_seq}): EXACT duplicate with history: {text}")
        else:
            for old in hist_contents:
                if abs(len(old) - len(text)) > 20:
                    continue
                ratio = difflib.SequenceMatcher(None, text, old).ratio()
                if ratio >= args.fuzzy_threshold:
                    errors.append(f"Row {i} (#{b_seq}): FUZZY duplicate ({ratio:.2f}) with history: NEW={text} | OLD={old}")
                    break

        # Dedup within draft
        if text in draft_contents:
            errors.append(f"Row {i} (#{b_seq}): EXACT duplicate within draft: {text}")
        else:
            for prev_t in draft_contents:
                ratio = difflib.SequenceMatcher(None, text, prev_t).ratio()
                if ratio >= args.fuzzy_threshold:
                    errors.append(f"Row {i} (#{b_seq}): FUZZY duplicate ({ratio:.2f}) within draft: {text} | {prev_t}")
                    break
        draft_contents.append(text)

    # 3. Combine existing_same_day + draft for whole-day quota & anti-clumping checks
    combined = existing_same_day + draft
    if len(combined) != args.expected_total:
        errors.append(f"Day {target_date} total count is {len(combined)} (existing={len(existing_same_day)} + draft={len(draft)}), expected {args.expected_total}")

    cat_counts = Counter(r[2].strip() for r in combined)
    if len(combined) == 47:
        for cat, tgt in TARGET_QUOTA.items():
            if cat_counts.get(cat, 0) != tgt:
                errors.append(f"Category quota mismatch for {cat}: got {cat_counts.get(cat, 0)}, expected {tgt}")

    # Anti-clumping checks across boundary (prev_row -> draft[0] -> ... -> draft[-1])
    seq_to_check = ([prev_row] if prev_row else []) + draft
    for idx in range(1, len(seq_to_check)):
        prev_r = seq_to_check[idx - 1]
        cur_r = seq_to_check[idx]
        if prev_r[2].strip() == cur_r[2].strip():
            errors.append(f"Adjacent same category ({cur_r[2]}): #{prev_r[1]} -> #{cur_r[1]}")
        p_txt, c_txt = prev_r[3].strip(), cur_r[3].strip()
        if len(p_txt) >= 2 and len(c_txt) >= 2 and p_txt[:2] == c_txt[:2]:
            errors.append(f"Adjacent same first-2-chars ({c_txt[:2]}): #{prev_r[1]} -> #{cur_r[1]}")
        shared_topics = detect_topics(p_txt) & detect_topics(c_txt)
        if shared_topics:
            errors.append(f"Adjacent same topic {shared_topics}: #{prev_r[1]} ({p_txt}) -> #{cur_r[1]} ({c_txt})")

    # Festival / holiday spacing check across combined day
    fest_indices = [
        idx for idx, r in enumerate(combined)
        if ("跨年元旦" in detect_topics(r[3])) or ("限定" in r[8])
    ]
    if len(fest_indices) > 11:
        errors.append(f"Too many festival/holiday posts on {target_date}: {len(fest_indices)} (max 10-11)")
    for a, b in zip(fest_indices, fest_indices[1:]):
        if b - a < 4:
            errors.append(f"Festival posts too close (gap={b-a-1} < 3): #{combined[a][1]} -> #{combined[b][1]}")

    # Style summary checks
    med_len = statistics.median(lengths)
    if not (22 <= med_len <= 30):
        warnings.append(f"Draft median length {med_len:.1f} outside ideal 24-28 (acceptable 22-30)")
    if end_punct_count > 2:
        errors.append(f"Too many period/exclamation endings in draft: {end_punct_count}")

    all_emoji = sum(1 for r in combined if EMOJI_RE.search(r[3]))
    if len(combined) == 47 and not (1 <= all_emoji <= 4):
        warnings.append(f"Whole-day emoji count is {all_emoji} (ideal 2-3)")

    print(f"=== QA SUMMARY v1.1.0 ({target_date}) ===")
    print(f"Existing same-day: {len(existing_same_day)} | Draft: {len(draft)} | Combined: {len(combined)}")
    print(f"Draft length min/median/max: {min(lengths)} / {med_len:.1f} / {max(lengths)}")
    print(f"Draft end-qmark: {end_qmark_count} | end-period/excl: {end_punct_count} | Whole-day emoji: {all_emoji}")
    print(f"Whole-day categories: {dict(cat_counts)}")
    print(f"Draft forum tags (J): {dict(tag_counts)}")
    print(f"Festival/holiday posts: {len(fest_indices)} at positions {fest_indices}")

    if warnings:
        print(f"\nWARNINGS ({len(warnings)}):")
        for w in warnings:
            print("  -", w)

    if errors:
        print(f"\nFAIL - ERRORS ({len(errors)}):")
        for e in errors:
            print("  -", e)
        sys.exit(1)

    print("\nPASS - ALL HARD CHECKS PASSED (0 ERRORS)!")


if __name__ == "__main__":
    main()
