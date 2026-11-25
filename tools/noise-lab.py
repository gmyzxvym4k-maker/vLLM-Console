#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""noise-lab.py — 满载啸叫的「录音指纹」分析与档位对比（零依赖，不改 GPU 任何设置）。

用途：把"听着好像好点了"变成可比较、可复现的数字。三个子命令：

  analyze <录音>          单段：dBFS(A) / 倍频程能量 / 窄带音调峰 / 谐波族 → 判定属类
  compare <录音...>       多段：档位 → 相对电平 → 主峰 → 相似度分组（判断"改了到底有没有用"）
  plan                    打印采集协议：该录哪几种状态、gpu-ctl 怎么切档、文件怎么命名

口径必须先说清楚（不然数字会被误读）：
  · 内置麦克风没有声压级校准，所以输出的是 **dBFS(A)**（满量程相对值）。
    绝对值不能拿去和别处/别的设备比，但"同一台 Mac、同一位置、同一增益"下的
    相对差值可信 —— 降噪档位对比要的正是这个差值。
  · macOS 的「麦克风模式」必须是「标准」（或「宽谱」）；选「语音隔离」会主动
    压制稳态噪音，等于把啸叫从录音里抹掉，测出来的东西全废。
  · 判定口径：
      ≥1 kHz 窄带峰 + 整数倍谐波族      → 电感/MLCC 啸叫（VRM/HBM 供电路径）
      <300 Hz 峰 + 谐波族               → 低频嗡鸣（电源电感 / 水泵电机）
      无窄带峰、3k+ 占比高              → 宽频（风噪 / 水流 / 轴承）
  · 采样率 48 kHz，最高只看 fs/2；手机/笔记本麦在 16 kHz 以上会滚降，
    所以 16 kHz 以上的读数只能当参考。

在 Mac 上录：QuickTime Player → 文件 → 新建音频录制（存 .m4a）；
本脚本会自动用 macOS 自带的 afconvert 转成 WAV，不需要装 ffmpeg。
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave

import numpy as np

BAND_CENTERS = [31.5, 63, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
# 1/3 倍频程中心：只用于"两段录音是不是同一种噪声"的形状比较（10 个倍频程太粗，
# 会把宽频底噪和窄带啸叫都算成"像"，实测差异看不出来）
THIRD_OCT = [40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
             1000, 1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000,
             10000, 12500, 16000]


# ---------------------------------------------------------------- 读音频 ----
def _to_wav(path):
    """非 WAV（QuickTime 的 .m4a 等）用 macOS 自带 afconvert 转 16bit PCM。"""
    if path.lower().endswith((".wav", ".wave")):
        return path
    ac = shutil.which("afconvert")
    if not ac:
        sys.exit("输入不是 WAV，且本机没有 afconvert（macOS 自带）。请先转成 16bit WAV。")
    out = os.path.join(tempfile.mkdtemp(prefix="noise-lab-"), "conv.wav")
    r = subprocess.run([ac, "-f", "WAVE", "-d", "LEI16", path, out],
                       capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(out):
        sys.exit("afconvert 转换失败：%s" % ((r.stderr or r.stdout).strip()[:300]))
    return out


SPAN_RE = re.compile(r"^(.*):(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)$")


def split_span(path):
    """解析 `文件:起-止`（秒）切片写法；不是切片写法就原样返回。

    一段连续录音里往往同时包含"满载"和"停机后安静"两种状态——
    实测一份 73.7 s 的录音，47 s 之后高频段掉了 9 dB。能切片就不用让人重录。
    """
    m = SPAN_RE.match(path)
    if m and os.path.exists(m.group(1)):
        a, b = float(m.group(2)), float(m.group(3))
        if b > a:
            return m.group(1), a, b
    return path, None, None


def read_wav(path, start=None, end=None):
    """返回 (单声道混音, fs, 通道数, 位深, 各声道矩阵或 None)。

    声道矩阵单独留着，是因为"左右是否相关"本身就是一条重要证据：
    真实的同一房间、同一来源的立体声记录，左右高度相关；
    左右几乎不相关说明每个声道被独立处理过（通话/语音链路的逐声道降噪），
    而那种处理会把稳态音调直接抹掉 —— 实测一份微信传回的录音相关系数只有 0.26。
    """
    path = _to_wav(path)
    with wave.open(path, "rb") as w:
        fs, nch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    elif sw == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v & 0x800000, v - 0x1000000, v)
        x = v.astype(np.float64) / 8388608.0
    elif sw == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        sys.exit("不支持的位深：%d bit" % (sw * 8))
    if start is not None or end is not None:
        fs_ = float(fs)
        # 平铺数据是"帧 × 声道"交错的：帧号要乘声道数才是样本下标
        nframes = len(x) // nch
        i0 = int(max(0.0, start or 0.0) * fs_)
        i1 = int(min(float(nframes), end if end is not None else 1e18) * fs_)
        if i1 > i0:
            x = x[i0 * nch:i1 * nch]
    chans = None
    if nch > 1:
        chans = x.reshape(-1, nch)
        x = chans.mean(axis=1)
    return x, fs, nch, sw, chans


# ------------------------------------------------------------ 频谱与电平 ----
def a_weight(f):
    """IEC 61672 A 计权（线性幅度权重）。"""
    f = np.asarray(f, dtype=np.float64)
    f2 = f * f
    num = 12194.0 ** 2 * f2 * f2
    den = ((f2 + 20.6 ** 2)
           * np.sqrt((f2 + 107.7 ** 2) * (f2 + 737.9 ** 2))
           * (f2 + 12194.0 ** 2))
    return 10.0 ** ((20.0 * np.log10(np.maximum(num / np.maximum(den, 1e-30), 1e-30)) + 2.0) / 20.0)


def spectrum(x, fs):
    n = len(x)
    nfft = 8192
    while nfft > 2048 and nfft > n:
        nfft //= 2
    hop = nfft // 2
    win = np.hanning(nfft)
    acc = np.zeros(nfft // 2 + 1)
    frames = 0
    for start in range(0, max(1, n - nfft + 1), hop):
        seg = x[start:start + nfft]
        if len(seg) < nfft:
            seg = np.pad(seg, (0, nfft - len(seg)))
        spec = np.fft.rfft(seg * win)
        acc += (spec.real ** 2 + spec.imag ** 2)
        frames += 1
    acc /= max(1, frames)
    freqs = np.fft.rfftfreq(nfft, 1.0 / fs)
    return freqs, acc, nfft


def band_table(freqs, psd):
    """倍频程分带能量占比（几何分界 center/√2 ~ center*√2）。"""
    total = float(np.sum(psd[1:]))
    rows = {}
    for c in BAND_CENTERS:
        lo, hi = c / math.sqrt(2.0), c * math.sqrt(2.0)
        m = (freqs >= lo) & (freqs < hi)
        e = float(np.sum(psd[m]))
        rows[c] = {"energy_pct": (100.0 * e / total) if total > 0 else 0.0,
                   "db": 10.0 * math.log10(e + 1e-30)}
    return rows


def third_octave(freqs, psd):
    """1/3 倍频程形状向量（dB），`compare` 的相似度就建立在这上面。"""
    out = []
    for c in THIRD_OCT:
        lo, hi = c * 2 ** (-1 / 6.0), c * 2 ** (1 / 6.0)
        m = (freqs >= lo) & (freqs < hi)
        e = float(np.sum(psd[m]))
        out.append(10.0 * math.log10(e + 1e-30))
    return out


def find_peaks(freqs, psd, fs, max_peaks=12, min_prom=10.0, min_narrow=3.0):
    """窄带音调峰：高于 1/6 倍频程邻域中位数 min_prom dB 的局部极大。

    两条门槛缺一不可，实测各踩过一次坑：
      · min_prom   突出度——只比邻域底噪高多少（宽频隆起过不了）
      · min_narrow 窄带性——峰两侧 ±3 bin 平均比自己低多少（±1/12 倍频程的宽包能过
        突出度门槛，但它不是音调而是共振包；只靠 min_prom 会把它当啸叫）
    """
    db = 10.0 * np.log10(np.maximum(psd, 1e-30))
    cands = []
    for i in range(4, len(db) - 4):
        if db[i] <= db[i - 1] or db[i] <= db[i + 1]:
            continue
        half = max(4, int(i * (2.0 ** (1.0 / 6.0) - 1.0)))
        lo, hi = max(0, i - half), min(len(db), i + half + 1)
        prom = float(db[i] - np.median(db[lo:hi]))
        wings = float(np.mean(np.r_[db[i - 3:i], db[i + 1:i + 4]]))
        narrow = float(db[i] - wings)
        if freqs[i] < 40.0 or prom < min_prom or narrow < min_narrow:
            continue
        cands.append((prom, narrow, i))
    cands.sort(reverse=True)
    out, taken = [], []
    for prom, narrow, i in cands:
        if any(abs(i - j) <= 3 for j in taken):
            continue
        taken.append(i)
        # 抛物线插值细化频率
        l, c, r = db[i - 1], db[i], db[i + 1]
        denom = (l - 2.0 * c + r)
        delta = 0.5 * (l - r) / denom if abs(denom) > 1e-9 else 0.0
        f = float(freqs[i] + delta * (freqs[1] - freqs[0]))
        out.append({"f": round(f, 2), "prom": round(prom, 1),
                    "narrow": round(narrow, 1), "db": round(float(c), 1)})
        if len(out) >= max_peaks:
            break
    return out


def harmonic_family(peaks, fs):
    """找能把多个峰解释成整数倍的那个 f0（谐波族 = 开关电源/电机的指纹）。

    坑：只按"吻合数 × 突出度"打分，会把 120 Hz 族误判成 40 Hz 族（×3 ×6 ×9 ×12 同样吻合）。
    所以先看「基波在不在」——f0 本身有峰才算真基频，没有的候选只可能是次谐波解。
    """
    if len(peaks) < 3:
        return None
    cands = set()
    for i in range(len(peaks)):
        for j in range(i + 1, len(peaks)):
            d = abs(peaks[j]["f"] - peaks[i]["f"])
            if 40.0 <= d <= fs / 2.0:
                cands.add(round(d, 2))
    for p in peaks:
        for k in (2, 3, 4, 5, 6, 7, 8):
            cands.add(round(p["f"] / k, 2))
    best = None
    for f0 in cands:
        if f0 < 40.0 or f0 > 8000.0:
            continue
        tol = max(0.02 * f0, 4.0)
        hits, score, members, has_fund = 0, 0.0, [], False
        for p in peaks:
            k = int(round(p["f"] / f0))
            if k < 1 or abs(p["f"] - k * f0) > tol:
                continue
            hits += 1
            score += p["prom"]
            if k == 1:
                has_fund = True
            members.append({"k": k, "f": p["f"], "prom": p["prom"]})
        if hits < 3:
            continue
        # 同一个峰家族不算谐波族：三个 16 kHz 的相邻小峰全落在「×6」上时，
        # 只按吻合数会判出「基频 2680 Hz」这种假结论（真实录音实测踩过）。
        # 必须至少 3 个互不相同的谐波次号，才承认是谐波族。
        if len({m["k"] for m in members}) < 3:
            continue
        key = (has_fund, hits, score)
        if best is None or key > (best["has_fund"], best["hits"], best["score"]):
            best = {"f0": round(f0, 2), "hits": hits, "score": round(score, 1),
                    "has_fund": has_fund,
                    "members": sorted(members, key=lambda m: m["k"])}
    return best


def verdict_of(res):
    """按口径给属类 + 理由。返回 (标签, 置信度, 理由列表)。"""
    b = res["bands"]
    hi = sum(b[c]["energy_pct"] for c in (2000, 4000, 8000, 16000))
    fam = res["harmonic"]
    top = res["peaks"][0] if res["peaks"] else None
    reasons = []
    if not res["peaks"]:
        reasons.append("400 Hz–%d Hz 范围内没有任何窄带峰（突出度 <10 dB 或不够窄）"
                       % (res["fs"] // 2))
        if hi >= 8.0:
            reasons.append("2 kHz 以上能量占 %.1f%% → 宽频、高频底噪为主" % hi)
            return "宽频噪（也可能是被降噪处理掉了音调）", "中", reasons
        reasons.append("能量集中在低频段")
        return "低频宽频噪（气流/水流/环境）", "中", reasons
    if fam and fam["hits"] >= 3 and fam["f0"] >= 800.0 and hi >= 2.0:
        tag = "电感/MLCC 啸叫（谐波族）"
        conf = "高" if (fam["hits"] >= 4 and top and top["prom"] >= 12) else "中"
        reasons.append("检出 %.0f Hz 谐波族，%d 个峰吻合" % (fam["f0"], fam["hits"]))
        reasons.append("2 kHz 以上能量占 %.1f%%（宽带风噪一般 <2%%）" % hi)
        return tag, conf, reasons
    if fam and fam["hits"] >= 3 and fam["f0"] < 300.0:
        reasons.append("谐波族基频 %.0f Hz（电源电感/水泵电机都在这个区间）" % fam["f0"])
        return "低频嗡鸣（电源/水泵）", "中", reasons
    if top and top["f"] >= 1000.0 and top["prom"] >= 12.0:
        reasons.append("主峰 %.0f Hz（高于底噪 %.1f dB），但没成谐波族" % (top["f"], top["prom"]))
        return "单频啸叫（单一谐振点）", "中", reasons
    reasons.append("有窄带峰但既不构成谐波族、也不够突出（主峰 %.0f Hz / %.1f dB）"
                   % (top["f"], top["prom"]))
    return "混合 / 未定性", "低", reasons


def hf_share_by_second(x, fs):
    """逐秒算 2 kHz 以上能量占比与它的绝对电平。

    判"有没有被动态处理"必须看**绝对电平**，不能看占比：实测一份手机录音，
    高频占比在 4%~75% 之间跳，看着像降噪在动——但高频绝对电平一直是 31 dB±1.5，
    占比跳只是因为低频段在跳（开头一下磕碰 40 dB、后面 24 dB）。拿占比当判据会误报。
    真正被降噪/AGC 处理过的录音，高频绝对电平会跟着增益一起上下十几 dB。
    """
    shares, levels = [], []
    for s in range(int(len(x) / fs)):
        seg = x[s * fs:(s + 1) * fs]
        if len(seg) < 512:
            continue
        freqs, psd, _ = spectrum(seg - np.mean(seg), fs)
        tot = float(np.sum(psd[1:]))
        if tot <= 0:
            continue
        m = (freqs >= 2000) & (freqs <= 20000)
        e = float(np.sum(psd[m]))
        shares.append(100.0 * e / tot)
        levels.append(10.0 * math.log10(e + 1e-30))
    return shares, levels


def _lowpass(x, fs, fc):
    """廉价低通（滑动平均 + 抽取），只用来算低频段左右声道相关。"""
    k = max(1, int(fs / max(fc, 1.0)))
    kern = np.ones(k) / k
    return np.convolve(x, kern, mode="same")[::k]


def analyze_file(path):
    path, start, end = split_span(path)
    x, fs, nch, sw, chans = read_wav(path, start, end)
    x = x - float(np.mean(x))
    dur = len(x) / float(fs)
    rms = float(np.sqrt(np.mean(x ** 2))) if len(x) else 0.0
    dbfs = 20.0 * math.log10(max(rms, 1e-9))
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    sd = float(np.std(x))
    kurt = float(np.mean(((x - float(np.mean(x))) / sd) ** 4)) if sd > 0 else 0.0
    ch_corr = None
    ch_corr_low = None
    if chans is not None and chans.shape[1] >= 2:
        a, b = chans[:, 0], chans[:, 1]
        if np.std(a) > 1e-6 and np.std(b) > 1e-6:
            ch_corr = float(np.corrcoef(a, b)[0, 1])
            # 全带相关低是正常的（两只麦相距十几厘米就够把高频相关打散）；
            # 只有低频段都不相关才说明两个声道各自被处理过。
            la, lb = _lowpass(a - a.mean(), fs, 400.0), _lowpass(b - b.mean(), fs, 400.0)
            if np.std(la) > 1e-9 and np.std(lb) > 1e-9:
                ch_corr_low = float(np.corrcoef(la, lb)[0, 1])
    freqs, psd, nfft = spectrum(x, fs)
    total = float(np.sum(psd[1:]))
    w = a_weight(freqs)
    aw = float(np.sum(psd[1:] * w[1:] ** 2))
    dba = dbfs + (10.0 * math.log10(aw / total) if total > 0 and aw > 0 else 0.0)
    peaks = find_peaks(freqs, psd, fs)
    label = os.path.basename(path)
    if start is not None or end is not None:
        label += " [%g-%g s]" % (start or 0.0, end if end is not None else dur)
    res = {"file": label, "fs": fs, "dur_s": round(dur, 2),
           "span": None if start is None and end is None else [start or 0.0, end],
           "channels": nch, "bit_depth": sw * 8, "frames_per_fft": nfft,
           "rms_dbfs": round(dbfs, 1), "dba_dbfs": round(dba, 1),
           "peak_dbfs": round(20.0 * math.log10(max(peak, 1e-9)), 1),
           "kurtosis": round(kurt, 2), "ch_corr": None if ch_corr is None else round(ch_corr, 3),
           "ch_corr_low": None if ch_corr_low is None else round(ch_corr_low, 3),
           "bands": band_table(freqs, psd), "third_oct": third_octave(freqs, psd),
           "peaks": peaks}
    res["harmonic"] = harmonic_family(peaks, fs)
    tag, conf, reasons = verdict_of(res)
    res.update(label=tag, confidence=conf, reasons=reasons)
    res["hi_share_pct"] = round(sum(res["bands"][c]["energy_pct"]
                                    for c in (2000, 4000, 8000, 16000)), 2)
    # 录音质量告警：这些情况会让频谱判断失真，先修录音再谈结论
    warns = []
    if dur < 5.0:
        warns.append("时长不足 5 s（建议 15 s），稳态噪声还没盖过环境突变")
    if peak >= 0.999:
        warns.append("削顶/削波（峰值 dBFS ≥ -0.1），谐波会被削波产物污染")
    if dbfs < -60.0:
        warns.append("电平很低（RMS < -60 dBFS），麦克风增益太低或离得太远")
    shares, levels = hf_share_by_second(x, fs)
    if len(levels) >= 3:
        res["hf_share_by_s"] = [round(v, 1) for v in shares]
        res["hf_level_by_s"] = [round(v, 1) for v in levels]
        lv_spread = max(levels) - min(levels)
        if lv_spread > 10.0:
            warns.append("高频段绝对电平逐秒至少 %.0f dB 起伏（%.1f~%.1f dB）——动态降噪/AGC "
                         "在动，稳态音调会被这类处理直接抹掉，判不了属类"
                         % (lv_spread, min(levels), max(levels)))
    if ch_corr_low is not None and ch_corr_low < 0.3:
        warns.append("左右声道连 400 Hz 以下都不相关（r=%.2f）：两只麦的距离解释不了这个，"
                     "通常意味着两个声道被独立降噪/AGC 处理过" % ch_corr_low)
    if kurt > 8.0:
        warns.append("峭度 %.1f（高斯噪声≈3）：录音里有大量突发/碰撞/人声，"
                     "稳态啸叫容易被这些掩盖，建议在安静时段重录" % kurt)
    res["warnings"] = warns
    return res


# ------------------------------------------------------------- 相似度 ---- ----
def fingerprint(res):
    """把一段录音压成「谱形残差」向量，用于"这两段是不是同一种噪声"的比较。

    为什么不是直接比频谱形状：白噪声的能量随带宽走，相邻倍频程天然差 3 dB，
    整条谱是条斜线；拿斜线去和尖峰谱算相关系数会得到 0.7~0.8 这种假"很像"。
    所以先减掉 7 个 1/3 倍频程的滑动平均，只留「相对本地的突起」——这才是啸叫的指纹。
    返回向量 + 起伏度 std：起伏度 <1 dB 说明这段几乎没有窄带成分，相似度不可用
    （两段白噪声的相关系数是纯随机数，报出来只会误导）。
    """
    v = np.asarray(res["third_oct"], dtype=np.float64)
    k = 7
    pad = k // 2
    vp = np.pad(v, pad, mode="edge")
    base = np.convolve(vp, np.ones(k) / k, mode="same")[pad:pad + len(v)]
    r = v - base
    return r - np.mean(r), float(np.std(r))


def similarity(a, b):
    va, sa = fingerprint(a)
    vb, sb = fingerprint(b)
    if sa < 1.0 or sb < 1.0:
        return None
    na, nb = np.linalg.norm(va), np.linalg.norm(vb)
    if na < 1e-9 or nb < 1e-9:
        return None
    return float(np.dot(va, vb) / (na * nb))


# ---------------------------------------------------------------- 输出 ----
def print_one(res):
    print("文件      : %s" % res["file"])
    print("采样      : %d Hz · %d 通道 · %d bit · %.2f s · FFT %d 点"
          % (res["fs"], res["channels"], res["bit_depth"], res["dur_s"], res["frames_per_fft"]))
    print("电平      : RMS %.1f dBFS · A 计权 %.1f dBFS(A) · 峰值 %.1f dBFS"
          % (res["rms_dbfs"], res["dba_dbfs"], res["peak_dbfs"]))
    print("波形      : 峭度 %.2f%s"
          % (res["kurtosis"],
             (" · 左右声道相关 全带 r=%.3f / 低频 r=%.3f" % (res["ch_corr"], res["ch_corr_low"]))
             if res.get("ch_corr") is not None else " · 单声道"))
    print()
    print("倍频程能量（占比 / 绝对）")
    for c in BAND_CENTERS:
        row = res["bands"][c]
        bar = "#" * max(0, int(round(row["energy_pct"] / 2.0)))
        print("  %6.0f Hz  %6.1f%%  %7.1f dB  %s" % (c, row["energy_pct"], row["db"], bar))
    print()
    if res["peaks"]:
        print("窄带音调峰（高于邻域中位数 = 突出度）")
        for p in res["peaks"][:8]:
            print("  %8.1f Hz   突出度 %5.1f dB   窄带性 %4.1f dB   绝对 %6.1f dB"
                  % (p["f"], p["prom"], p.get("narrow", 0.0), p["db"]))
    else:
        print("窄带音调峰  : 无（全宽频）")
    fam = res["harmonic"]
    if fam:
        print("谐波族      : 基频 %.1f Hz，%d 个峰吻合（%s）"
              % (fam["f0"], fam["hits"], " ".join("×%d" % m["k"] for m in fam["members"])))
    print()
    print("判定      : %s（置信度 %s）" % (res["label"], res["confidence"]))
    for r in res["reasons"]:
        print("            · %s" % r)
    if res.get("warnings"):
        print("录音告警  : 以下问题会让频谱失真，先修录音再看结论")
        for w in res["warnings"]:
            print("            ! %s" % w)


def cmd_analyze(args):
    results = [analyze_file(p) for p in args.files]
    for i, res in enumerate(results):
        if i:
            print("\n" + "-" * 72 + "\n")
        print_one(res)
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))


def _psd_of(spec_string):
    """取一段录音（可带 :起-止 切片）的平均功率谱。"""
    path, a, b = split_span(spec_string)
    x, fs, nch, sw, chans = read_wav(path, a, b)
    x = x - float(np.mean(x))
    freqs, psd, nfft = spectrum(x, fs)
    return freqs, psd, fs, len(x) / float(fs)


def cmd_excess(args):
    """满载 − 空载 的谱差值：把录音链路固定的底噪抵消掉，只留负载相关的那部分。

    这是"降噪档位到底有没有用"的 KPI：单看整段 dB(A) 会被低频环境声淹没
    （实测一份录音，整段 A 计权只差 2.4 dB，但 4 kHz 以上差 10~17 dB）。
    """
    fr, L, fs, dl = _psd_of(args.load)
    _, I, _, di = _psd_of(args.idle)
    dbl = 10.0 * np.log10(np.maximum(L, 1e-30))
    dbi = 10.0 * np.log10(np.maximum(I, 1e-30))
    diff = dbl - dbi
    print("满载 %s（%.1f s）  vs  空载 %s（%.1f s）" % (args.load, dl, args.idle, di))
    print("\n1/3 倍频程差值（正数 = 满载时更强）")
    for c in THIRD_OCT:
        lo, hi = c * 2 ** (-1 / 6.0), c * 2 ** (1 / 6.0)
        m = (fr >= lo) & (fr < hi)
        d = float(diff[m].mean())
        bar = "+" * max(0, int(round(d / 2.0))) if d > 0 else "-" * max(0, int(round(-d / 2.0)))
        print("  %6.0f Hz  %+6.1f dB  %s" % (c, d, bar))

    def ratio(lo, hi):
        m = (fr >= lo) & (fr < hi)
        e = np.sum(L[m]) / max(np.sum(I[m]), 1e-30)
        return 10.0 * math.log10(max(e, 1e-30))

    full = ratio(20, 20000)
    hf = ratio(2000, 20000)
    lf = ratio(20, 2000)
    peak_c = max(THIRD_OCT, key=lambda c: float(diff[(fr >= c * 2 ** (-1 / 6.0)) & (fr < c * 2 ** (1 / 6.0))].mean()))
    print()
    print("全带能量比   : %+.1f dB" % full)
    print("20 Hz-2 kHz  : %+.1f dB" % lf)
    print("2 kHz-20 kHz : %+.1f dB   ← 啸叫看这一行" % hf)
    print("最强 1/3 倍频程: %.0f Hz" % peak_c)
    print()
    if hf >= 6.0 and lf <= 3.0:
        print("判定提示: 负载相关的成分集中在 2 kHz 以上、低频段几乎不动 →")
        print("          电学/压电型高频噪（电感或 MLCC 被开关纹波激发的机械共振），")
        print("          这类是「宽频包」而不是单一音调，所以找不到窄带峰是正常的。")
    elif hf >= 6.0:
        print("判定提示: 全频段都随负载升高，更像气流/水泵随温度提速，而不是纯电学啸叫。")
    elif abs(hf) < 3.0:
        print("判定提示: 两段几乎没有差别（<%s dB）——录音没捕捉到负载相关的声音，"
              % "3")
        print("          要么离得太远，要么录音机降噪把它削掉了。")
    else:
        print("判定提示: 差异不显著，建议重录配对样本。")


def cmd_compare(args):
    results = [analyze_file(p) for p in args.files]
    base = results[0]
    print("基准 = %s\n" % base["file"])
    print("%-30s %8s %8s %7s %10s %9s %7s %s"
          % ("文件", "dB(A)", "ΔdB(A)", "2k+%", "主峰 Hz", "谐波f0", "相似度", "判定"))
    print("-" * 126)
    flat = False
    for res in results:
        top = res["peaks"][0]["f"] if res["peaks"] else None
        fam = res["harmonic"]
        sim = similarity(base, res)
        flat = flat or sim is None
        print("%-30s %8.1f %+8.1f %7.1f %10s %9s %7s %s"
              % (res["file"][:30], res["dba_dbfs"],
                 res["dba_dbfs"] - base["dba_dbfs"], res["hi_share_pct"],
                 ("%.0f" % top) if top else "—",
                 ("%.0f" % fam["f0"]) if fam else "—",
                 "%.2f" % sim if sim is not None else "—", res["label"]))
    print("-" * 126)
    print("读法：")
    print("  ΔdB(A)  负值 = 比基准安静；绝对值 <1 dB 基本听不出差别（人耳约 3 dB 才明显）")
    print("  谐波f0  定位的关键：几段录音 f0 相同 = 同一个源头；f0 不同 = 各自独立的源")
    print("  相似度  ≥0.9 = 同一种噪声、只是音量变了；<0.7 = 噪声成分变了（换了来源或频段）")
    print("  2k+%    2 kHz 以上能量占比，啸叫场景正常在 2~20%，纯风噪通常 <2%")
    if flat:
        print("  相似度 — ：该录音频谱几乎全平（纯宽频），没有形状可比，只看 ΔdB(A) 与 2k+%")
    bad = [r["file"] for r in results if r.get("warnings")]
    if bad:
        print("\n注意：以下录音有质量告警，对比结论要打折（详见各自 analyze）：")
        for f in bad:
            print("  · %s" % f)


PLAN = """采集协议（同一台 Mac、同一位置、同一增益，否则差值不可比）

一、机位（先用胶带在地上标好，之后每次照放）
  A 位：距机箱背板 25–40 cm，麦口正对显卡挡板/电源出风口 —— 主测位，所有档位都在这录
  B 位：麦贴到电源出风口 10 cm —— 只用一次，用来判断"是不是电源在唱"
  C 位：麦贴到水泵 10 cm —— 只用一次

二、每段录音 15 s，切档后先等 20 s 让频率/温度稳态，再按录制。
    录之前在「控制中心 → 声音 → 麦克风模式」确认是「标准」。

    用手机录音机录的话（实测一份鸿蒙录音机的原始文件仍录不到音调）：
      · 录音机设置里关掉「降噪/智能降噪」——它专治稳态噪声，正好把啸叫削掉
      · 选「单声道」，两只麦相距十几厘米相位差会把高相干性打散，单声道更干净
      · 距离要压到 30 cm 以内；实测 17 s 的 m4a 只有 -37 dBFS RMS，等于离得太远
      · 传回电脑走微信「文件」，别走「语音消息」（后者会转成 SILK 重编码）

三、状态清单（文件名照抄，compare 会按这个顺序排）
    ⚠ 先录满载、再立刻录空载，两次之间不要换机位——配对样本是唯一能自证的证据。
  S2_pl210_unlock.wav        四卡满载 · 210 W · 不锁频   ← 现状基准
  S0_idle.wav                紧接着空载：停掉所有推理请求，等 30 s 再录
  S1_one_gpu.wav             单卡满载（只留一个实例），其余卡空载
  S3_pl210_lock1200.wav      四卡满载 · 210 W · 锁 1200–1300 MHz
  S4_pl180_unlock.wav        四卡满载 · 180 W · 不锁频
  S5_pl150_unlock.wav        四卡满载 · 150 W · 不锁频
  B_psu_near.wav             B 位录音（此时保持 S2 状态）
  C_pump_near.wav            C 位录音（此时保持 S2 状态）

四、切档命令（都走白名单脚本，不碰引擎参数；改完记得回滚）
  gpu-ctl pl 180 all
  gpu-ctl pl 150 all
  gpu-ctl lock 1200 1300 all
  gpu-ctl unlock all
  gpu-ctl pl 210 all
  回滚检查：gpu-ctl status --json   # power_limit / sm_clock 与预期一致再收工

五、判定树（拿到录音后照着走）
  B_psu_near 与 S2 谐波族 f0 相同  → 电源在唱：换电源/加余量是第一优先级
  B 位不同、S3 比 S2 的 f0 消失或突出度降 ≥6 dB → 是 VRM 频率跳变：锁频有效，留下
  S4/S5 的 dB(A) 单调下降但 f0 不变     → 只是电流变小：按"每 dB 换多少 tok/s"决定档位
  S1 单卡就有、S2 只是更响            → 每张卡各自在唱：走减振/隔音，软件到头了
  C_pump_near 是主峰来源              → 先把泵转速固定试一遍

六、分析
  python3 tools/noise-lab.py analyze noise/S2_pl210_unlock.wav
  python3 tools/noise-lab.py compare noise/*.wav
  # 降噪 KPI（最重要的一条）：满载−空载 的谱差值，把录音链路固定底噪抵消掉
  python3 tools/noise-lab.py excess noise/S2_pl210_unlock.wav noise/S0_idle.wav

  一段连续录音里同时有满载和停机两种状态时，不用重录，直接切片：
  python3 tools/noise-lab.py excess 录音.m4a:0-46.5 录音.m4a:47-73.7
"""


def cmd_plan(_args):
    print(PLAN)


def main():
    ap = argparse.ArgumentParser(description="满载啸叫录音指纹分析 / 档位对比",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("analyze", help="单段录音分析")
    a.add_argument("files", nargs="+")
    a.add_argument("--json", action="store_true", help="末尾附带 JSON（便于存档）")
    a.set_defaults(func=cmd_analyze)

    e = sub.add_parser("excess", help="满载−空载 谱差值（降噪 KPI）")
    e.add_argument("load", help="满载录音（可写 文件:起-止）")
    e.add_argument("idle", help="空载录音（可写 文件:起-止）")
    e.set_defaults(func=cmd_excess)

    c = sub.add_parser("compare", help="多段录音横向对比")
    c.add_argument("files", nargs="+")
    c.set_defaults(func=cmd_compare)

    p = sub.add_parser("plan", help="打印采集协议")
    p.set_defaults(func=cmd_plan)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
