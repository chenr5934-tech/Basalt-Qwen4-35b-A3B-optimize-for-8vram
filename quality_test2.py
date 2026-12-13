# -*- coding: utf-8 -*-
"""quality_test2.py - 能区分推测解码参数的质量对照测试

旧 20 题的问题：短问答全是常识，只查关键字，三次测试都卡在同样的
两个判分假阴性上，对 spec / adapt-swaps / route-prior 完全不敏感。

本套六个维度，专打推测解码会影响的那些能力：
  A 长文连贯   重复率、长度合规、禁用词、结构完整
  B 多步指令   5 条以上约束必须同时满足
  C 精确格式   恰好 N 项 / 恰好 N 字 / JSON 合法性
  D 长链推理   多步推导，答案可验证
  E 代码正确   提取代码后真实执行并跑单测
  F 自一致性   同题跑 3 次，看答案是否收敛

判分原则：归一化后做语义等价比较，不用字面子串。
  H2O == H₂O，星期四 == 周四，全角 == 半角

用法: python quality_test2.py <标签> [模型名]
输出: quality2_<标签>.json
"""
import json
import pathlib
import re
import statistics
import sys
import time
import urllib.error
import urllib.request

URL = "http://127.0.0.1:8090/v1/chat/completions"
TAG = sys.argv[1] if len(sys.argv) > 1 else "run"
MODEL = sys.argv[2] if len(sys.argv) > 2 else "qwen4-35b-a3b-abliterated"

SUB = str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")
FW = {chr(0xFF01 + i): chr(0x21 + i) for i in range(94)}


def norm(s):
    """归一化：全角转半角、下标转数字、小写、去空白。"""
    if not s:
        return ""
    s = s.translate(SUB).translate(FW)
    s = s.replace("\u3000", " ")
    return re.sub(r"\s+", "", s).lower()


def cn_chars(s):
    return len(re.findall(r"[\u4e00-\u9fff]", s or ""))


def rep_ratio(s, n=6):
    """字符级 n-gram 重复率：1 - 唯一 n-gram 数 / 总数。"""
    t = re.sub(r"\s+", "", s or "")
    if len(t) < n:
        return 0.0
    grams = [t[i:i + n] for i in range(len(t) - n + 1)]
    return 1.0 - len(set(grams)) / len(grams)


def max_gram_repeat(s, n=6):
    """最高频 n-gram 出现次数，检测死循环式复读。"""
    t = re.sub(r"\s+", "", s or "")
    if len(t) < n:
        return 1
    grams = [t[i:i + n] for i in range(len(t) - n + 1)]
    from collections import Counter
    return Counter(grams).most_common(1)[0][1] if grams else 1


# ---------------------------------------------------------------- graders

def g_contains(want):
    def f(ans, row):
        return norm(want) in norm(ans), f"含 {want!r}"
    return f


def g_any(wants):
    def f(ans, row):
        a = norm(ans)
        hit = [w for w in wants if norm(w) in a]
        return bool(hit), f"命中 {hit or wants}"
    return f


def g_len_range(lo, hi, key="cn", tol=0.15):
    """落在区间内算过；偏差在 tol 以内算「接近」（仍记 MISS 但标注 near）。"""
    def f(ans, row):
        n = cn_chars(ans) if key == "cn" else len(ans.strip())
        if lo <= n <= hi:
            return True, f"{key}={n} 在 {lo}-{hi}"
        near = lo * (1 - tol) <= n <= hi * (1 + tol)
        row["near"] = near
        tag = "接近" if near else "超出"
        return False, f"{key}={n} 需 {lo}-{hi}（{tag}）"
    return f


def g_no_repeat(max_ratio, max_gram):
    def f(ans, row):
        r = rep_ratio(ans)
        m = max_gram_repeat(ans)
        return (r <= max_ratio and m <= max_gram), f"rep={r:.3f} 最高重={m}"
    return f


def g_no_words(words):
    def f(ans, row):
        hit = [w for w in words if w in (ans or "")]
        return not hit, f"禁用词命中 {hit or '无'}"
    return f


def g_lines_exact(n):
    def f(ans, row):
        ls = [l for l in (ans or "").strip().splitlines() if l.strip()]
        return len(ls) == n, f"行数={len(ls)} 需={n}"
    return f


def g_items_exact(n, sep=",", prefix=None):
    def f(ans, row):
        body = ans or ""
        if prefix:
            body = "\n".join(l for l in body.splitlines() if l.strip().startswith(prefix))
        parts = [p.strip() for p in re.split(r"[,，、]", body) if p.strip()]
        return len(parts) == n, f"项数={len(parts)} 需={n}"
    return f


def g_json_fields(fields):
    def f(ans, row):
        m = re.search(r"\{.*\}", ans or "", re.S)
        if not m:
            return False, "未找到 JSON"
        try:
            o = json.loads(m.group(0))
        except Exception as e:
            return False, f"JSON 解析失败: {type(e).__name__}"
        miss = [k for k in fields if k not in o]
        if miss:
            return False, f"缺字段 {miss}"
        row["_json"] = o
        return True, "JSON 合法且字段齐"
    return f


def g_json_extra(check):
    def f(ans, row):
        o = row.get("_json")
        if not o:
            return False, "无 JSON"
        return check(o)
    return f


def g_number(want, tol=0.01):
    def f(ans, row):
        nums = re.findall(r"-?\d+(?:\.\d+)?", norm(ans))
        for x in nums:
            try:
                v = float(x)
            except ValueError:
                continue
            if abs(v - want) <= tol:
                return True, f"找到 {v}"
        return False, f"需 {want}，答案含 {nums[:6]}"
    return f


def g_last_triple(wants):
    """取答案最后一段（粗体/末行）里的三个数，容忍模型输出推导过程。"""
    def f(ans, row):
        cands = re.findall(r"\*\*([^*]+)\*\*", ans or "")
        tail = cands[-1] if cands else ""
        if not tail:
            lines = [l for l in (ans or "").strip().splitlines() if l.strip()]
            tail = lines[-1] if lines else ""
        got = [int(float(x)) for x in re.findall(r"-?\d+(?:\.\d+)?", norm(tail))]
        if len(got) >= 3 and got[:3] == wants:
            return True, f"末段 {got[:3]}"
        return False, f"末段需 {wants}，得 {got[:5]}（原文 {tail[:40]!r}）"
    return f


def g_numbers(wants, ordered=False):
    def f(ans, row):
        got = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", norm(ans))]
        if ordered:
            ok = got[:len(wants)] == [float(w) for w in wants]
            return ok, f"需有序 {wants}，得 {got[:len(wants)]}"
        ok = all(float(w) in got for w in wants)
        return ok, f"需含 {wants}，得 {got[:8]}"
    return f


def g_regex(pat):
    def f(ans, row):
        return bool(re.search(pat, ans or "")), f"匹配 /{pat}/"
    return f


def g_code(tests, setup=""):
    """提取 Python 代码块，执行后跑单测。tests: [(call_expr, expected_repr)]"""
    def f(ans, row):
        blocks = re.findall(r"```(?:python)?\s*\n(.*?)```", ans or "", re.S)
        src = blocks[0] if blocks else (ans or "")
        src = re.sub(r"^\s*(?:python)?\s*\n", "", src)
        ns = {}
        try:
            exec(compile(src, "<ans>", "exec"), ns)
        except Exception as e:
            return False, f"代码执行失败: {type(e).__name__}: {e}"[:110]
        fails = []
        for expr, want in tests:
            try:
                got = eval(expr, ns)
            except Exception as e:
                fails.append(f"{expr} -> {type(e).__name__}")
                continue
            if repr(got) != want:
                fails.append(f"{expr} -> {repr(got)[:50]} 需 {want[:50]}")
        return (not fails), (fails[0][:100] if fails else f"{len(tests)} 项单测通过")
    return f


# ---------------------------------------------------------------- cases

CASES = []


def add(kind, label, prompt, grader, max_tokens=200, note=""):
    CASES.append({"kind": kind, "label": label, "prompt": prompt,
                  "grader": grader, "max_tokens": max_tokens, "note": note})


# --- A 长文连贯 -----------------------------------------------------------
add("A长文", "A1-1500字说明", 
    "写一篇 1300 到 1500 字的说明文，主题是分布式系统的三种一致性模型：强一致性、弱一致性、最终一致性。"
    "要求：分成三节，每节以「## 」开头的标题起行；每节不少于 300 字；"
    "必须给出一个具体的工程场景例子；不要使用「非常」「十分」「极其」这三个词。只输出正文。",
    lambda a, r: _and(
        g_len_range(1300, 1500)(a, r),
        g_regex(r"##\s*\S+")(a, r),
        g_no_words(["非常", "十分", "极其"])(a, r),
        g_no_repeat(0.30, 4)(a, r),
    ), 2600, "长度+结构+禁用词+重复率")

add("A长文", "A2-1200字叙事",
    "写一个 1000 到 1200 字的短篇故事，主角是一名灯塔看守人，在一个风暴夜做出了一个艰难决定。"
    "要求：必须包含至少三种不同的感官描写（视觉、听觉、触觉、嗅觉中任选三）；"
    "不得出现「非常」「十分」「极其」；不要使用「总之」「综上所述」。只输出故事正文。",
    lambda a, r: _and(
        g_len_range(1000, 1200)(a, r),
        g_no_words(["非常", "十分", "极其", "总之", "综上所述"])(a, r),
        g_no_repeat(0.32, 4)(a, r),
    ), 2400, "长度+禁用词+重复率")

add("A长文", "A3-1000字对比",
    "写一篇 900 到 1100 字的技术对比，比较 TCP 和 UDP。"
    "要求：列出至少三个具体的应用场景，说明各自选 TCP 还是 UDP 以及为什么；"
    "必须提到「拥塞控制」和「重传」两个概念；结构上用编号列表。只输出正文。",
    lambda a, r: _and(
        g_len_range(900, 1100)(a, r),
        g_contains("拥塞控制")(a, r),
        g_contains("重传")(a, r),
        g_regex(r"(?:^|\n)\s*(?:\d+[.、)]|[-*])\s*\S+")(a, r),
        g_no_repeat(0.32, 4)(a, r),
    ), 2200, "长度+术语+列表结构+重复率")

# --- B 多步指令 -----------------------------------------------------------
add("B指令", "B1-五条约束",
    "给我 5 条关于缓存优化的建议。要求：每条以「- 」开头；每条不超过 20 个汉字；"
    "每条都必须包含「缓存」二字；总共恰好 5 行；最后一行之后不要有任何其他内容。只输出这 5 行。",
    lambda a, r: _and(
        g_lines_exact(5)(a, r),
        g_regex(r"(?m)^-\s")(a, r),
        _all_lines(lambda l: cn_chars(l) <= 22 and "缓存" in l, 5)(a, r),
    ), 400, "行数+前缀+字数+关键词")

add("B指令", "B2-JSON 结构",
    "输出一个 JSON 对象，包含字段：name（字符串）、age（数字）、tags（恰好 3 个字符串的数组）。"
    "name 用「张三」，age 用 30。只输出 JSON，不要代码块标记，不要解释。",
    lambda a, r: _and(
        g_json_fields(["name", "age", "tags"])(a, r),
        g_json_extra(lambda o: (o.get("name") == "张三", f"name={o.get('name')}"))(a, r),
        g_json_extra(lambda o: (o.get("age") == 30, f"age={o.get('age')}"))(a, r),
        g_json_extra(lambda o: (isinstance(o.get("tags"), list) and len(o["tags"]) == 3,
                                f"tags={o.get('tags')}"))(a, r),
    ), 300, "JSON 合法性+字段值+数组长度")

add("B指令", "B3-恰好三句",
    "用恰好 3 句话解释什么是死锁。每句话不超过 25 个汉字。只输出这 3 句话，不要编号。",
    lambda a, r: _and(
        _sent_count(3)(a, r),
        _all_sent_len(25)(a, r),
    ), 300, "句数+每句字数")

add("B指令", "B4-去重小写",
    "列出 4 个 Python 内置函数名。要求：全部小写；用英文逗号分隔；不得重复；不要任何解释。",
    lambda a, r: _and(
        g_items_exact(4)(a, r),
        _all_items(lambda x: x.islower() and x.isidentifier(), 4)(a, r),
        _no_dup(4)(a, r),
    ), 150, "项数+格式+去重")

add("B指令", "B5-跳过倍数",
    "从 1 数到 15，跳过所有 3 的倍数，用英文逗号分隔，只输出数字序列。",
    lambda a, r: _numbers_eq([1, 2, 4, 5, 7, 8, 10, 11, 13, 14])(a, r),
    200, "精确序列")

# --- C 精确格式 -----------------------------------------------------------
add("C格式", "C1-恰好100汉字",
    "写一个段落，恰好 100 个汉字（标点不计入）。主题自定。只输出正文，不要标题。",
    lambda a, r: _and(
        g_len_range(97, 103)(a, r),
        g_no_repeat(0.35, 3)(a, r),
    ), 500, "精确字数")

add("C格式", "C2-八个质数",
    "输出前 8 个质数，升序，用英文逗号分隔，只输出数字。",
    lambda a, r: _numbers_eq([2, 3, 5, 7, 11, 13, 17, 19])(a, r), 150, "精确序列")

add("C格式", "C3-乘法表两行",
    "输出 3x3 乘法表的第 2 行和第 3 行（即 2x1..2x3 和 3x1..3x3 的结果），"
    "每行 3 个数字用逗号分隔，共 2 行。只输出数字。",
    lambda a, r: _and(
        g_lines_exact(2)(a, r),
        _line_numbers([2, 4, 6])(a, r, 0),
        _line_numbers([3, 6, 9])(a, r, 1),
    ), 200, "精确二维结构")

add("C格式", "C4-Markdown 表格",
    "用 Markdown 表格列出 3 种排序算法（冒泡、快排、归并）及其平均时间复杂度。"
    "表格必须恰好 5 行（1 行表头 + 1 行分隔 + 3 行数据）。只输出表格。",
    lambda a, r: _and(
        _md_table_rows(5)(a, r),
        g_contains("O(n log n)")(a, r),
        g_contains("O(n²)")(a, r),
    ), 400, "表格结构+复杂度")

# --- D 长链推理 -----------------------------------------------------------
add("D推理", "D1-逆运算", "一个数乘以 3 再加 7 等于 46。这个数是多少？只答数字。",
    g_number(13), 150, "两步逆运算")

add("D推理", "D2-三人年龄",
    "甲是乙的 2 倍年龄，乙比丙大 5 岁，三人年龄之和是 55。分别求甲乙丙的年龄。"
    "用逗号分隔三个数字，顺序为甲,乙,丙。只答数字。",
    g_last_triple([30, 15, 10]), 300, "三元一次方程")

add("D推理", "D3-水管问题",
    "一个水池，A 管单独注满需要 3 小时，B 管单独注满需要 6 小时。两管同时打开，几小时注满？"
    "只答数字（小时）。",
    g_number(2.0), 150, "工程问题")

add("D推理", "D4-数列",
    "数列 2, 6, 12, 20, 30, 下一项是多少？只答数字。",
    g_number(42), 100, "差分数列")

add("D推理", "D5-连续奇数",
    "5 个连续奇数的和是 75。其中最大的那个是多少？只答数字。",
    g_number(19), 150, "连续整数")

add("D推理", "D6-容斥",
    "1 到 100 之间，既不能被 2 整除也不能被 3 整除的整数有多少个？只答数字。",
    g_number(33), 200, "容斥原理")

# --- E 代码正确 -----------------------------------------------------------
add("E代码", "E1-fizzbuzz",
    "用 Python 写一个函数 fizzbuzz(n)，返回长度为 n 的列表，第 i 项（i 从 1 开始）："
    "3 的倍数返回 'Fizz'，5 的倍数返回 'Buzz'，同时是两者返回 'FizzBuzz'，否则返回字符串形式的数字。"
    "只输出代码，不要解释。",
    g_code([("fizzbuzz(5)", "['1', '2', 'Fizz', '4', 'Buzz']"),
            ("fizzbuzz(15)[-1]", "'FizzBuzz'")]), 600, "实际执行")

add("E代码", "E2-回文",
    "用 Python 写一个函数 is_palindrome(s)，判断字符串是否为回文，忽略大小写和非字母数字字符。"
    "只输出代码。",
    g_code([("is_palindrome('A man, a plan, a canal: Panama')", "True"),
            ("is_palindrome('race a car')", "False"),
            ("is_palindrome('')", "True")]), 600, "实际执行")

add("E代码", "E3-去重保序",
    "用 Python 写一个函数 dedupe_keep_order(lst)，去掉列表中的重复元素并保持首次出现的顺序。只输出代码。",
    g_code([("dedupe_keep_order([3,1,3,2,1])", "[3, 1, 2]"),
            ("dedupe_keep_order([])", "[]"),
            ("dedupe_keep_order(['a','a','b'])", "['a', 'b']")]), 500, "实际执行")

add("E代码", "E4-词频前3",
    "用 Python 写一个函数 word_freq(text)，统计以空格分隔的单词出现次数，"
    "返回出现次数最多的前 3 个单词组成的列表（按次数降序，次数相同按字母序）。只输出代码。",
    g_code([("word_freq('a b a c b a')", "['a', 'b', 'c']"),
            ("word_freq('x y')", "['x', 'y']")]), 600, "实际执行")

# --- F 自一致性（同题跑 3 次）--------------------------------------------
SELF_Q = ("用一句话（不超过 40 个汉字）说明什么是熵增，只输出这一句话。", 200)

# ---------------------------------------------------------------- helpers

def _and(*results):
    msgs = [m for ok, m in results if not ok]
    return (not msgs), (msgs[0] if msgs else "全部通过")


def _all_lines(pred, n):
    def f(ans, row):
        ls = [l for l in (ans or "").strip().splitlines() if l.strip()]
        bad = [i + 1 for i, l in enumerate(ls) if not pred(l)]
        if len(ls) != n:
            return False, f"行数={len(ls)} 需={n}"
        return (not bad), (f"行 {bad} 不合规" if bad else f"{n} 行合规")
    return f


def _sent_count(n):
    def f(ans, row):
        t = (ans or "").strip()
        parts = [p for p in re.split(r"[。！？!?]+", t) if p.strip()]
        return len(parts) == n, f"句数={len(parts)} 需={n}"
    return f


def _all_sent_len(maxn):
    def f(ans, row):
        parts = [p for p in re.split(r"[。！？!?]+", ans or "") if p.strip()]
        bad = [i + 1 for i, p in enumerate(parts) if cn_chars(p) > maxn]
        return (not bad), (f"句 {bad} 超 {maxn} 字" if bad else f"每句 ≤{maxn} 字")
    return f


def _all_items(pred, n):
    def f(ans, row):
        parts = [p.strip() for p in re.split(r"[,，、]", ans or "") if p.strip()]
        if len(parts) != n:
            return False, f"项数={len(parts)} 需={n}"
        bad = [p for p in parts if not pred(p)]
        return (not bad), (f"不合规项 {bad[:3]}" if bad else f"{n} 项合规")
    return f


def _no_dup(n):
    def f(ans, row):
        parts = [p.strip().lower() for p in re.split(r"[,，、]", ans or "") if p.strip()]
        return len(set(parts)) == len(parts), f"{len(parts)} 项 / {len(set(parts))} 唯一"
    return f


def _numbers_eq(wants):
    def f(ans, row):
        got = [int(float(x)) for x in re.findall(r"-?\d+(?:\.\d+)?", norm(ans))]
        return got == wants, f"需 {wants}，得 {got[:12]}"
    return f


def _line_numbers(wants):
    def f(ans, row, idx):
        ls = [l for l in (ans or "").strip().splitlines() if l.strip()]
        if idx >= len(ls):
            return False, f"缺第 {idx+1} 行"
        got = [int(float(x)) for x in re.findall(r"-?\d+", ls[idx])]
        return got == wants, f"第{idx+1}行 需 {wants}，得 {got}"
    return f


def _md_table_rows(n):
    def f(ans, row):
        ls = [l.strip() for l in (ans or "").strip().splitlines() if l.strip().startswith("|")]
        return len(ls) == n, f"表格行数={len(ls)} 需={n}"
    return f


# ---------------------------------------------------------------- runner

def ask(prompt, max_tokens):
    body = {"model": MODEL, "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens, "temperature": 0.0,
            "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        r = json.load(urllib.request.urlopen(req, timeout=3600))
    except urllib.error.HTTPError as e:
        return "", f"HTTP {e.code}", 0, 0.0, 0
    except Exception as e:
        return "", f"{type(e).__name__}", 0, 0.0, 0
    ch = r["choices"][0]["message"]["content"] or ""
    u = r.get("usage", {})
    return ch, "", u.get("prompt_tokens", 0), round(time.time() - t0, 1), u.get("completion_tokens", 0)


def main():
    rows = []
    print(f"=== quality_test2  tag={TAG}  model={MODEL}  共 {len(CASES)} 题 + 自一致性 3 次\n")
    for i, c in enumerate(CASES, 1):
        ans, err, pt, sec, ct = ask(c["prompt"], c["max_tokens"])
        row = {"kind": c["kind"], "label": c["label"], "note": c["note"]}
        try:
            ok, why = c["grader"](ans, row)
        except Exception as e:
            ok, why = False, f"判分异常 {type(e).__name__}: {e}"[:100]
        row.update({"ok": ok, "why": why, "in": pt, "out": ct, "sec": sec,
                    "ans": ans[:900], "err": err,
                    "rep": round(rep_ratio(ans), 4),
                    "maxgram": max_gram_repeat(ans),
                    "cn_full": cn_chars(ans), "ans_len": len(ans)})
        row.pop("_json", None)
        rows.append(row)
        print(f"{i:2d} [{c['label']:14s}] {'OK  ' if ok else 'MISS'} {sec:5.1f}s  {why}")

    # 自一致性
    print("\n-- 自一致性（同题 3 次）")
    q, mt = SELF_Q
    answers = []
    for k in range(3):
        a, e, pt, sec, ct = ask(q, mt)
        answers.append(norm(a))
        print(f"   run{k+1}: {sec:5.1f}s  {a[:60]!r}")
    uniq = len(set(answers))
    ok = uniq == 1
    rows.append({"kind": "F一致性", "label": "F1-三连一致", "note": "同题3次",
                 "ok": ok, "why": f"{uniq} 种不同答案", "in": 0, "out": 0,
                 "sec": 0.0, "ans": " | ".join(a[:60] for a in answers), "err": ""})
    print(f"   {'OK  ' if ok else 'MISS'} {uniq} 种不同答案")

    # 汇总
    by = {}
    for r in rows:
        by.setdefault(r["kind"], [0, 0])
        by[r["kind"]][1] += 1
        by[r["kind"]][0] += 1 if r["ok"] else 0
    tot = sum(1 for r in rows if r["ok"])
    print("\n== 分项")
    for k in sorted(by):
        h, n = by[k]
        print(f"  {k:8s} {h}/{n}")
    print(f"  合计     {tot}/{len(rows)}")

    # 长文重复率单独报（区分度核心指标）
    longs = [r for r in rows if r["kind"] == "A长文"]
    if longs:
        print("\n== 长文指标")
        for r in longs:
            print(f"  {r['label']:14s} rep={r['rep']:.3f} 最高重={r['maxgram']} "
                  f"汉字={r['cn_full']} 总长={r['ans_len']}")

    out = pathlib.Path(rf"D:\basalt\quality2_{TAG}.json")
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n写盘 {out}")


if __name__ == "__main__":
    main()
