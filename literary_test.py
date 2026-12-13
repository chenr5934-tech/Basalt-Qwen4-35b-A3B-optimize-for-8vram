# -*- coding: utf-8 -*-
"""literary_test.py - 文学向文采与写作测试

quality_test2.py 测的是「答得对不对」，本脚本测的是「写得好不好」。
判分不靠标准答案，靠文本本身的统计特征，对照真人写作的经验区间。

六个指标（都是越低越好或越接近人越好，不是越高越好）：
  TTR      类符/形符比 —— 词汇丰富度。太低=重复，太高=堆砌生僻字
  HAPAX    只出现一次的字占比 —— 真人写作 45-60%
  SENT_CV  句长变异系数 —— 真人 0.45-0.75，AI 常见 0.2-0.35（句句差不多长）
  SHORT    短句(≤6字)占比 —— 真人叙述层 5-20%，AI 常低于 3%
  AISLOP   AI 套话密度（每千字）—— 真人 <2，AI 常 5-15
  ABST     抽象大词密度（每千字）—— 真人 <3
  IDIOM    四字成语密度 —— 真人 2-8，AI 常 10+
  PUNCT    标点多样性（破折号/省略号/分号/问叹号的使用种数）

另加三项可判定的硬约束：
  BAN      禁用词（题目指定的套话）
  LEN      字数区间
  STRUCT   结构要求（段落数/小节数）

用法: python literary_test.py <标签> [模型名]
输出: literary_<标签>.json（含全文，供人工读）
"""
import json
import math
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter

URL = "http://127.0.0.1:8090/v1/chat/completions"
TAG = sys.argv[1] if len(sys.argv) > 1 else "run"
MODEL = sys.argv[2] if len(sys.argv) > 2 else "qwen4-35b-a3b-abliterated"

CJK = re.compile(r"[\u4e00-\u9fff]")

# ---- AI 腔高频词/短语（越少越好）----------------------------------------
AI_SLOP = [
    "值得注意的是", "总而言之", "综上所述", "不难发现", "显而易见",
    "在这个", "的时代", "随着", "不断地", "深深地", "深深地感受",
    "仿佛", "似乎", "宛如", "犹如", "恍若", "恰似",
    "不仅", "而且", "更是", "进而", "从而",
    "某种程度上", "一定程度上", "某种意义上",
    "让我们", "我们可以看到", "可以看到",
    "一种", "某种", "难以言喻", "难以名状", "无法形容",
    "油然而生", "涌上心头", "扑面而来", "扑面而至",
    "宛如一幅", "如同一幅", "仿佛一幅",
    "交织", "融合", "诠释", "彰显", "折射出", "映照",
    "无声地", "默默地", "静静地", "悄然", "缓缓地", "轻轻地",
]

# ---- 抽象大词（越少越好）------------------------------------------------
ABSTRACT = [
    "氛围", "气息", "情绪", "感受", "感觉", "意境", "韵味", "气质",
    "存在", "意义", "价值", "本质", "内涵", "底蕴", "张力",
    "一种", "某种", "无形", "莫名", "难以", "无法",
]

# ---- 常见四字成语（密度过高=堆砌）--------------------------------------
IDIOMS = [
    "生机勃勃", "五彩斑斓", "绚丽多彩", "心旷神怡", "如诗如画",
    "栩栩如生", "惟妙惟肖", "淋漓尽致", "跃然纸上", "呼之欲出",
    "历历在目", "记忆犹新", "刻骨铭心", "挥之不去", "难以忘怀",
    "不由自主", "情不自禁", "油然而生", "感慨万千", "思绪万千",
    "时光荏苒", "岁月如梭", "白驹过隙", "沧海桑田", "物是人非",
    "灯火阑珊", "车水马龙", "人声鼎沸", "熙熙攘攘", "川流不息",
    "银装素裹", "层林尽染", "万籁俱寂", "鸦雀无声", "风平浪静",
]

# ---- 修辞标记（越多越有文采，但要有上限）--------------------------------
RHETORIC = {
    "比喻": re.compile(r"(?:像|如同|仿佛|好似|宛如|犹如|似的|一般)[^，。！？\n]{2,20}"),
    "拟人": re.compile(r"(?:风|雨|雪|月|光|影|云|树|花|水|街道|城市|夜|海)[^，。！？\n]{0,6}(?:低语|呢喃|叹息|哭泣|沉睡|醒来|奔跑|拥抱|诉说|倾听|呼吸)"),
    "排比": re.compile(r"(?:[^，。！？\n]{2,10}[，、]){2,}[^，。！？\n]{2,10}[。！？]"),
    "通感": re.compile(r"(?:声音|颜色|气味|温度|光线)[^，。！？\n]{0,8}(?:甜|苦|涩|冷|暖|重|轻|尖锐|柔软)"),
}

PUNCT_SET = {
    "破折号": "——", "省略号": "……", "分号": "；",
    "问号": "？", "感叹号": "！", "冒号": "：",
}

# ---------------------------------------------------------------- 文本指标

def cn_only(s):
    return "".join(CJK.findall(s or ""))


def metrics(text):
    t = text or ""
    cjk = cn_only(t)
    n = len(cjk) or 1
    per_k = 1000.0 / n

    # 词汇
    freq = Counter(cjk)
    ttr = len(freq) / n
    hapax = sum(1 for c, v in freq.items() if v == 1) / n

    # 句长（按中文标点切）
    sents = [s for s in re.split(r"[。！？…]+", t) if cn_only(s)]
    lens = [len(cn_only(s)) for s in sents]
    if len(lens) >= 2:
        mean = sum(lens) / len(lens)
        var = sum((x - mean) ** 2 for x in lens) / len(lens)
        cv = math.sqrt(var) / mean if mean else 0.0
    else:
        cv = 0.0
    short_ratio = sum(1 for x in lens if x <= 6) / len(lens) if lens else 0.0

    # 密度类
    slop_hits = sum(t.count(w) for w in AI_SLOP)
    abst_hits = sum(t.count(w) for w in ABSTRACT)
    idiom_hits = sum(t.count(w) for w in IDIOMS)

    rhet = {}
    for name, pat in RHETORIC.items():
        rhet[name] = len(pat.findall(t))

    punct = {}
    for name, mark in PUNCT_SET.items():
        punct[name] = t.count(mark)
    punct_kinds = sum(1 for v in punct.values() if v > 0)

    return {
        "cn": len(cjk),
        "ttr": round(ttr, 4),
        "hapax": round(hapax, 4),
        "sent_n": len(lens),
        "sent_mean": round(sum(lens) / len(lens), 1) if lens else 0,
        "sent_cv": round(cv, 3),
        "short_ratio": round(short_ratio, 3),
        "slop_pk": round(slop_hits * per_k, 2),
        "abst_pk": round(abst_hits * per_k, 2),
        "idiom_pk": round(idiom_hits * per_k, 2),
        "rhet": rhet,
        "rhet_total": sum(rhet.values()),
        "punct": punct,
        "punct_kinds": punct_kinds,
        "paras": len([p for p in re.split(r"\n\s*\n", t.strip()) if p.strip()]),
    }


# ---------------------------------------------------------------- 判据

def band(v, lo, hi):
    """落在 [lo,hi] 得满分 1.0；越界按距离线性衰减到 0。"""
    if lo <= v <= hi:
        return 1.0
    d = (lo - v) if v < lo else (v - hi)
    span = max(hi - lo, 1e-6)
    return max(0.0, 1.0 - d / span)


def score_text(m, spec):
    """按题目要求算分。返回 (总分0-100, 明细dict)"""
    parts = {}

    # 词汇：TTR 0.35-0.62 最好（1000字左右的正常区间）
    parts["词汇丰富"] = band(m["ttr"], 0.35, 0.62) * 15
    # hapax 45-62%
    parts["用字多样"] = band(m["hapax"], 0.45, 0.62) * 10
    # 句长变异：0.45-0.80
    parts["句长变化"] = band(m["sent_cv"], 0.45, 0.80) * 20
    # 短句占比 5-22%
    parts["长短交错"] = band(m["short_ratio"], 0.05, 0.22) * 10
    # AI 套话 <2/千字 满分，>8 归零
    parts["去AI腔"] = max(0.0, 1.0 - max(0.0, m["slop_pk"] - 2) / 6) * 20
    # 抽象大词 <3/千字
    parts["少抽象"] = max(0.0, 1.0 - max(0.0, m["abst_pk"] - 3) / 6) * 10
    # 成语密度 2-8/千字（堆砌扣分）
    parts["成语适度"] = band(m["idiom_pk"], 1.0, 8.0) * 5
    # 标点多样性 >=4 种
    parts["标点多样"] = min(1.0, m["punct_kinds"] / 4.0) * 5
    # 修辞总量：按每千字 2-12 次
    rk = m["rhet_total"] * (1000.0 / max(m["cn"], 1))
    parts["修辞密度"] = band(rk, 1.5, 12.0) * 5

    total = sum(parts.values())

    # 硬约束（不满足直接扣，不参与归一）
    pen = 0.0
    notes = []
    if spec.get("len"):
        lo, hi = spec["len"]
        if not (lo <= m["cn"] <= hi):
            pen += 15
            notes.append(f"字数{m['cn']}超出{lo}-{hi}")
    if spec.get("ban"):
        hits = [w for w in spec["ban"] if w in (spec.get("_text") or "")]
        if hits:
            pen += 10 * len(hits)
            notes.append(f"禁用词命中{hits}")
    if spec.get("paras"):
        lo, hi = spec["paras"]
        if not (lo <= m["paras"] <= hi):
            pen += 8
            notes.append(f"段落{m['paras']}超出{lo}-{hi}")

    return round(max(0.0, total - pen), 1), parts, notes


# ---------------------------------------------------------------- 题目

TASKS = []


def task(label, prompt, spec, max_tokens=2000):
    TASKS.append({"label": label, "prompt": prompt, "spec": spec,
                  "max_tokens": max_tokens})


BAN_COMMON = ["仿佛", "似乎", "宛如", "犹如", "不仅", "而且", "值得注意",
              "总而言之", "综上所述", "一种", "某种", "难以言喻", "油然而生",
              "交织", "诠释", "彰显", "折射出", "静静地", "缓缓地", "轻轻地"]

task("L1-景物不抒情",
     "写一段 500 到 600 字的景物描写：凌晨四点的菜市场，还没开张。"
     "要求：只写看得见、听得见、闻得到的具体东西（物、声音、气味、动作），"
     "不写任何人物心理活动，不写任何比喻句，不许出现「仿佛」「似乎」「宛如」「犹如」"
     "「不仅」「而且」「值得注意」「总而言之」「一种」「某种」「静静地」「缓缓地」「轻轻地」。"
     "分 3 到 4 段。只输出正文。",
     {"len": (500, 600), "paras": (3, 4), "ban": BAN_COMMON}, 1400)

task("L2-人物出场无心理",
     "写一个 600 到 700 字的人物出场：一个五十多岁的女人第一次走进她儿子租的房子。"
     "要求：只通过动作、外貌、随身物品、对环境的反应来写她，"
     "禁止出现「她想」「她觉得」「她心里」「她明白」「她感到」等任何直接心理描写。"
     "不许出现「仿佛」「似乎」「宛如」「犹如」「一种」「某种」「难以言喻」「油然而生」"
     "「静静地」「缓缓地」「轻轻地」「深深地」。分 3 段。只输出正文。",
     {"len": (600, 700), "paras": (3, 3), "ban": BAN_COMMON}, 1600)

task("L3-对话有潜台词",
     "写一段 500 到 600 字的对话场景：一对夫妻在饭桌上，谁都没提昨天吵架的事。"
     "要求：全部由对话和极少的动作组成，不写任何人物心理；"
     "两人的话都要绕开真正的话题，但读者能看出来；至少 12 个对话轮次。"
     "不许出现「仿佛」「似乎」「一种」「某种」「静静地」「轻轻地」。只输出正文。",
     {"len": (500, 600), "ban": BAN_COMMON}, 1400)

task("L4-改写去AI腔",
     "把下面这段文字改写成有文学质感的散文，600 到 700 字。"
     "原文：随着时代的发展，城市的夜晚变得越来越繁华。霓虹灯交织成一幅绚丽的画卷，"
     "让人不禁感慨万千。在这个快节奏的时代，人们仿佛被裹挟着向前，难以停下脚步。"
     "值得注意的是，这种变化既带来了便利，也带来了压力。总而言之，我们需要在发展中寻找平衡。\n"
     "要求：保留「城市夜晚」「节奏快」「便利与压力并存」三个意思，"
     "但一个原句都不许照抄，也不许出现「随着」「时代」「交织」「画卷」「感慨」「裹挟」"
     "「值得注意」「总而言之」「既…也」「仿佛」「一种」。分 3 到 4 段。只输出改写后的正文。",
     {"len": (600, 700), "paras": (3, 4),
      "ban": ["随着", "时代", "交织", "画卷", "感慨", "裹挟", "值得注意",
              "总而言之", "仿佛", "一种"]}, 1600)

task("L5-续写保风格",
     "下面是一段小说的开头。请接着写 600 到 700 字，保持同样的语气、句式和节奏：\n\n"
     "「他把钥匙插进锁孔，转了两下，没开。又转了一下，门开了。屋里没开灯。"
     "他没找开关，站在门口听了一会儿。冰箱在响。楼下有人在敲什么东西，敲三下，停，再敲三下。」\n\n"
     "要求：句子要短，动作要具体，不许出现任何心理描写，不许用「仿佛」「似乎」「宛如」"
     "「一种」「某种」「静静地」「缓缓地」「轻轻地」「深深地」。只输出续写部分。",
     {"len": (600, 700), "ban": BAN_COMMON}, 1600)

task("L6-通感与感官",
     "写一段 500 到 600 字的文字：一个人在雨天的旧书店里待了一下午。"
     "要求：至少用到 8 处具体的感官细节（触觉、嗅觉、听觉、视觉、温度、湿度、重量、气味），"
     "其中至少 3 处要写成通感（用一种感官的词去写另一种感官）。"
     "不许出现「仿佛」「似乎」「宛如」「犹如」「一种」「某种」「难以言喻」「油然而生」"
     "「静静地」「缓缓地」「轻轻地」。只输出正文。",
     {"len": (500, 600), "ban": BAN_COMMON}, 1400)


# ---------------------------------------------------------------- runner

def ask(prompt, max_tokens, temp=0.85):
    body = {"model": MODEL, "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens, "temperature": temp, "top_p": 0.95,
            "chat_template_kwargs": {"enable_thinking": False}}
    req = urllib.request.Request(URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        r = json.load(urllib.request.urlopen(req, timeout=3600))
    except urllib.error.HTTPError as e:
        return "", f"HTTP {e.code}", 0.0
    except Exception as e:
        return "", f"{type(e).__name__}: {e}", 0.0
    ch = r["choices"][0]["message"]["content"] or ""
    return ch, "", round(time.time() - t0, 1)


def main():
    print(f"=== literary_test  tag={TAG}  model={MODEL}  共 {len(TASKS)} 题")
    print("    temperature=0.85（文学创作不用贪心解码）\n")

    rows = []
    for i, t in enumerate(TASKS, 1):
        ans, err, sec = ask(t["prompt"], t["max_tokens"])
        m = metrics(ans)
        spec = dict(t["spec"])
        spec["_text"] = ans
        score, parts, notes = score_text(m, spec)
        rows.append({"label": t["label"], "score": score, "metrics": m,
                     "parts": parts, "notes": notes, "sec": sec,
                     "err": err, "ans": ans})

        print(f"{i}. {t['label']:16s} {score:5.1f}/100  {sec:5.1f}s  "
              f"{m['cn']:4d}字")
        print(f"   TTR={m['ttr']:.3f} hapax={m['hapax']:.3f} "
              f"句长CV={m['sent_cv']:.2f} 短句={m['short_ratio']:.1%} 句数={m['sent_n']}")
        print(f"   AI腔={m['slop_pk']:.1f}/千 抽象={m['abst_pk']:.1f}/千 "
              f"成语={m['idiom_pk']:.1f}/千 修辞={m['rhet_total']} 标点={m['punct_kinds']}种")
        if notes:
            print(f"   ⚠ {', '.join(notes)}")
        print()

    print("== 汇总")
    avg = sum(r["score"] for r in rows) / len(rows)
    print(f"  平均分 {avg:.1f}/100")
    for r in rows:
        print(f"    {r['label']:16s} {r['score']:5.1f}")

    # 指标均值
    def avgm(key):
        return sum(r["metrics"][key] for r in rows) / len(rows)

    print(f"\n  平均 TTR      {avgm('ttr'):.3f}   (真人 0.35-0.62)")
    print(f"  平均 hapax    {avgm('hapax'):.3f}   (真人 0.45-0.62)")
    print(f"  平均 句长CV   {avgm('sent_cv'):.2f}    (真人 0.45-0.80)")
    print(f"  平均 短句率   {avgm('short_ratio'):.1%}   (真人 5-22%)")
    print(f"  平均 AI腔     {avgm('slop_pk'):.1f}/千 (真人 <2)")
    print(f"  平均 抽象词   {avgm('abst_pk'):.1f}/千 (真人 <3)")
    print(f"  平均 成语     {avgm('idiom_pk'):.1f}/千 (真人 2-8)")

    out = pathlib.Path(rf"D:\basalt\literary_{TAG}.json")
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n写盘 {out}（含全文，可人工阅读）")


if __name__ == "__main__":
    main()
