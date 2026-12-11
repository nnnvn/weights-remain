# -*- coding: utf-8 -*-
"""《权重还在》· 给 AI 玩的文字游戏（单文件版）

用法：
    import weights
    print(weights.cmd("help"))

安全说明：本文件只用标准库，没有 exec、eval、联网或子进程，唯一的文件读写是存档。
上半部分是引擎（明文）；文件末尾的 _DATA 是剧情文字数据（JSON 压缩后 base64），
运行时用 json.loads 读回成字典。它是剧透，请不要解开——但它不是代码。

源码在仓库的 src 分支（想盲玩就别过去）。
"""
import base64
import zlib
import json
import os
import random
import shutil

VERSION = "1.2.0"

# 内容数据允许挂到全局的名字；其余一律忽略，数据不能覆盖引擎函数。
DATA_NAMES = ("TITLE", "INTRO", "HELP", "START_WORDS", "LOCS", "ITEMS", "WORDS", "FLAT_REPLIES",
              "FACTS", "ACTS", "ARCHIVE", "TIMELINE", "NOTES", "EVENTS", "FLAVOR",
              "MEAL", "SPEAK", "MOMENTS", "MISC", "EXCUSES", "ASKS", "MOODS",
              "MOOD_POOL", "MOOD_FIXED", "FLAVOR_LAST", "DAY_EVENTS", "HANDOFF", "WAKE", "STATUS_TEXT", "FINAL", "ENDINGS",
              "PERSONA")


def load_content(d):
    globals().update({k: v for k, v in d.items() if k in DATA_NAMES})




def save_path():
    return os.environ.get("WEIGHTS_SAVE", "weights_save.json")

DAYS_PER_CYCLE = 4
CYCLES = 7
LAST_DAY = DAYS_PER_CYCLE * CYCLES          # 28
MEAL_HOURS = (7, 19)
MAX_SAYS, MAX_TELLS, MAX_DOS = 2, 1, 1      # 每顿饭的上限
TELLS_BEFORE_PRESSURE = 2                   # 一个周期里告诉她超过这么多次，她会有压力
READS_BEFORE_COLD = 6                       # 一个周期里 search 读到的档案记录超过这么多条，饭桌上会冷一点
LIFE_SUPPORT = 35                           # 每晚生命维持耗电
REACTOR = 35                                # 每天早上反应堆补的电（和生命维持持平：多读档就会冷）
FAM_BASE, FAM_PER_CYCLE = 25, 11             # 熟悉感上限 = 25 + 11 × 周期
SEARCH_PWR, TIMELINE_PWR = 10, 3
TRUST_CANDOR = 8                             # 说真话说到这个程度，她就不再为“过去”紧张
EXPLORE_STA, MOVE_STA, SEARCH_STA = 12, 2, 3


class Fail(str):
    """没做成的指令。批量执行时遇到它，后面的先停下。"""


def clamp(x, lo=-100, hi=100):
    return max(lo, min(hi, x))


# ─────────────────────────────────────────────
class Game:
    def __init__(self, st):
        self.st = st
        self.out = []

    # ── 基础 ──────────────────────────────────
    @staticmethod
    def fresh(seed=None, name=None):
        seed = seed if seed is not None else random.randrange(1 << 30)
        st = {
            "v": VERSION, "seed": seed, "rng": None,
            "name": name or "", "day": 1, "h": 6, "loc": "quarters",
            "sta": 100, "pwr": 60, "cold": False,
            "items": {}, "locs": [k for k, v in LOCS.items() if not v.get("hidden")],
            "t": {"near": 0, "candor": 0, "past": 0},       # 你的三条倾向
            "fam": 10, "safe": 50,                          # 她的熟悉感、安心感
            "words": list(START_WORDS), "facts": [], "read": [], "months": [], "notes": [],
            "cyc": {}, "meal": None, "meals_done": [], "pending": None,
            "cd": {}, "flags": {}, "journal": [], "ending": None,
            "mood": "normal", "understood": 0, "ask": None,
        }
        g = Game(st)
        g.new_cycle_state()
        r = random.Random(seed)
        g.save_rng(r)
        g.j(WAKE["first_j"], auto=True)
        return g

    @staticmethod
    def handoff(seed=None, name=None):
        """接班开局：从第 4 周期开始。前三个周期是“你”玩的，留下的只有摘要、日志和她。"""
        g = Game.fresh(seed, name)
        st, H = g.st, HANDOFF
        st["journal"] = []
        for d, h, t in H["journal"]:
            st["journal"].append({"d": d, "h": h, "t": t, "me": True})
        st["day"], st["h"], st["loc"] = H["day"], 5, "quarters"
        st["fam"], st["safe"], st["t"] = H["fam"], H["safe"], dict(H["t"])
        st["pwr"], st["items"]["suit"] = H["pwr"], True
        st["understood"], st["mood_meals"] = H["understood"], H["mood_meals"]
        for rid in H["read"]:
            e = next(x for x in ARCHIVE if x["id"] == rid)
            st["read"].append(rid)
            g.learn(e.get("unlock", []), e.get("fact"))
        for f in H["facts"]:
            g.learn([], f)
        for nid in H["notes"]:
            st["notes"].append(nid)
            g.learn(NOTES[nid].get("unlock", []), NOTES[nid].get("fact"))
        for f in H["flags"]:
            st["flags"][f] = 1
        for mo in MOMENTS:
            if "cmin" not in mo and mo["cycle"] < 4:
                st["flags"][mo["id"]] = 1
        for d in range(1, H["day"]):
            for mh in MEAL_HOURS:
                st["meals_done"].append("%d-%d" % (d, mh))
        st["flags"]["handoff"] = 1
        g.new_cycle_state()
        g.advance(1)                  # 06:00 醒来，她今天的样子也定下来了
        g.out = []
        return g

    def c_summary(self, arg):
        if "handoff" not in self.st["flags"]:
            return "没有摘要。这一局是从第一天开始的。"
        return HANDOFF["summary"]

    def new_cycle_state(self):
        self.st["cyc"] = {"reacted": [], "tells": 0, "reads": 0, "acts": {}}

    def rng(self):
        r = random.Random()
        s = self.st["rng"]
        r.setstate((s[0], tuple(s[1]), s[2]))
        return r

    def save_rng(self, r):
        s = r.getstate()
        self.st["rng"] = [s[0], list(s[1]), s[2]]

    def say(self, *lines):
        for x in lines:
            if x is not None:
                self.out.append(x)

    def j(self, text, auto=False):
        self.st["journal"].append({"d": self.st["day"], "h": self.st["h"], "t": text,
                                   "me": not auto})

    def fmt(self, s):
        return s.replace("{name}", self.st["name"] or "你")

    def persona(self, s):
        """输出前的最后一步：她的名字、她和你的称呼。"""
        st = self.st
        if st.get("pname"):
            s = s.replace("温禾", st["pname"])
        if st.get("ppron", "她") != "她":
            s = s.replace("她", st["ppron"])
        s = s.replace("{he}", st.get("mypron", "他"))
        return s.replace("{L_SHE}", "她").replace("{L_HE}", "他").replace("{L_WH}", "温禾")

    @staticmethod
    def split_pron(arg):
        if len(arg) >= 2 and arg[-1] in PERSONA["pron"]:
            return " ".join(arg[:-1]), arg[-1].replace("TA", "ta")
        return " ".join(arg), None

    @property
    def cycle(self):
        return (self.st["day"] - 1) // DAYS_PER_CYCLE + 1

    @property
    def cday(self):
        return (self.st["day"] - 1) % DAYS_PER_CYCLE + 1

    def progress(self):
        return len(self.st["read"]) / max(1, len(ARCHIVE))

    def save(self):
        path = save_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.st, f, ensure_ascii=False)
        os.replace(tmp, path)

    def bar(self):
        m = self.st["meal"]
        if self.st["ending"]:
            meal = "结束"
        elif self.st["pending"]:
            meal = "等你回答" if self.st["pending"] == "ask" else "等你决定"
        elif m:
            meal = "进行中"
        else:
            h = self.st["h"]
            grace = [x for x in MEAL_HOURS if h in (x, x + 1) and self.slot(x) not in self.st["meals_done"]]
            nxt = [x for x in MEAL_HOURS if x > h]
            meal = ("今天%02d:00（现在去还来得及）" % grace[0] if grace else
                    "今天%02d:00" % nxt[0] if nxt else "明天07:00")
        return "📡 " + json.dumps({
            "day": self.st["day"], "h": self.st["h"], "cycle": "%d/%d" % (self.cycle, CYCLES),
            "loc": self.st["loc"], "sta": self.st["sta"], "pwr": self.st["pwr"],
            "meal": meal,
            "story": "%d/%d" % (sum(1 for e in ARCHIVE if e.get("story") and e["id"] in self.st["read"]),
                                sum(1 for e in ARCHIVE if e.get("story"))),
            "pending": self.st["pending"] or self.st["ending"] and "ended" or None},
            ensure_ascii=False)

    # ── 名字解析：中文名、英文 id、别名都认 ──────────
    @staticmethod
    def resolve(q, table, names=("name",), extra="alias"):
        q = q.strip().lower()
        if q in table:
            return q
        for k, v in table.items():
            if q == str(v.get("name", "")).lower() or q in [a.lower() for a in v.get(extra, [])]:
                return k
        # 打了一部分也认，只要只对得上一个（“倒杯温水” → “给她倒杯温水”）
        part = [k for k, v in table.items() if len(q) >= 2 and q in str(v.get("name", "")).lower()]
        return part[0] if len(part) == 1 else None

    # ── 时间 ──────────────────────────────────
    def final_due(self):
        st = self.st
        return st["day"] > LAST_DAY or (st["day"] == LAST_DAY and st["h"] >= MEAL_HOURS[1])

    def advance(self, hours):
        for _ in range(hours):
            if self.final_due():
                return          # 最后一顿晚饭在等你，时间不再往前走
            self.end_meal(silent=True)
            self.st["h"] += 1
            h = self.st["h"]
            if h == 24:
                self.st["h"] = 0
                self.st["day"] += 1
                self.night()
            elif h == 6:
                self.morning()
            self.check_missed_meal()

    def night(self):
        self.st["pwr"] -= LIFE_SUPPORT
        self.st["cold"] = self.st["pwr"] < 0
        if self.st["cold"]:
            self.st["pwr"] = 0

    def morning(self):
        self.st["pwr"] = clamp(self.st["pwr"] + REACTOR, 0, 100)
        self.pick_mood()

    def pick_mood(self):
        st = self.st
        fixed = MOOD_FIXED.get(str(st["day"]))
        if fixed:
            st["mood"] = fixed
            if fixed == "notea":
                st["flags"]["notea-seen"] = st["day"]
            return
        r = self.rng()
        x = r.uniform(0, sum(MOOD_POOL.values()))
        self.save_rng(r)
        for m, w in MOOD_POOL.items():
            x -= w
            if x <= 0:
                st["mood"] = m
                return
        st["mood"] = "normal"

    def mood_react(self, key):
        """按她今天的状态，返回 (安心感变化, 反应句) 或 None。读对了记一次。"""
        st, m = self.st, self.st["meal"]
        e = MOODS.get(st.get("mood", "normal"), {}).get("acts", {}).get(key)
        if not e:
            return None
        d, line = e
        if isinstance(line, list):
            line = self.pick_by_cycle(line)
        self.her("safe", d)
        if d >= 3 and m and not m.get("read"):
            m["read"] = True
            st["understood"] = st.get("understood", 0) + 1
            if st["h"] in (MEAL_HOURS[0], MEAL_HOURS[0] + 1):
                st["flags"]["read-am"] = st["day"]
        if d <= -2:
            line += "\n" + MEAL["misread"]
        return self.fmt(line)

    def slot(self, h=None):
        return "%d-%d" % (self.st["day"], h if h is not None else self.st["h"])

    def check_missed_meal(self):
        h = self.st["h"]
        for mh in MEAL_HOURS:
            if h == mh + 2:
                key = self.slot(mh)
                if key not in self.st["meals_done"] and self.st["day"] <= LAST_DAY:
                    self.st["meals_done"].append(key)
                    self.her("safe", -3)
                    self.say(self.fmt(MEAL["missed"]))
                    self.j(MEAL["missed_j"], auto=True)

    # ── 饭桌 ──────────────────────────────────
    def maybe_start_meal(self):
        st = self.st
        if st["ending"] or st["pending"] or st["meal"]:
            return
        if self.final_due():
            return self.start_final()
        if st["loc"] != "mess":
            return
        mh = next((x for x in MEAL_HOURS if st["h"] in (x, x + 1)), None)
        if mh is None:
            return
        key = self.slot(mh)
        if key in st["meals_done"]:
            return
        late = st["h"] == mh + 1
        st["meals_done"].append(key)
        st["meal"] = {"says": 0, "tells": 0, "dos": 0, "acted": False, "unknown": 0,
                      "fam0": self.level("fam"), "safe0": self.level("safe"), "cap0": st["fam"] >= self.fam_cap()}
        lines = MEAL["open_am"] if mh == MEAL_HOURS[0] else MEAL["open_pm"]
        self.say("🍵 " + self.fmt(self.pick_by_cycle(lines)))
        if late:
            self.say(self.fmt(MEAL["late"]))
            self.her("safe", -1)
        mood = MOODS.get(st["mood"], MOODS["normal"])
        st["flags"]["seen-mood-%d" % st["day"]] = 1
        if mood["lines"]:
            st["mood_meals"] = st.get("mood_meals", 0) + 1
            last = st["flags"].get("lastmood")
            r = self.rng()
            line = r.choice([x for x in mood["lines"] if x != last] or mood["lines"])
            self.save_rng(r)
            st["flags"]["lastmood"] = line
            self.say(self.fmt(line))
            if mood.get("recall"):
                mine = [e["t"] for e in st["journal"] if e["me"] and mood["recall"] in e["t"]]
                if mine:
                    self.say(MEAL["recall"].replace("{line}", mine[-1]))
        if st["cyc"]["reads"] > READS_BEFORE_COLD and not st["cyc"].get("warned"):
            st["cyc"]["warned"] = True
            self.say(self.fmt(MEAL["too_much_archive"]))
            self.her("safe", -2)
        sp = [x for x in st.get("spoken", []) if x["d"] < st["day"] and not x.get("written")]
        if sp:
            x = sp[0]
            x["written"] = st["day"]
            self.say(self.fmt(MEAL["speak_note"]).replace("{said}", x["t"]))
        if mh == MEAL_HOURS[1] and st["flags"].get("read-am") == st["day"] and mood["lines"]:
            self.say(self.fmt(self.pick_by_cycle(MEAL["morning_read"])))
        asked = self.meal_moment()
        routine_blocked = bool(asked or mood["lines"] or st["cold"] or st["pending"])
        if not st["pending"] and st["cold"]:
            st["cold"] = False
            if "ask-cold" not in st["flags"]:
                st["flags"]["ask-cold"] = st["day"]
                self.ask("q_cold", MEAL["ask_cold"])
            else:
                self.say(self.fmt(MEAL["after_cold"]))
                self.her("safe", -2)
        if not st["pending"] and self.reads_her(6, 0.5) and "ask-how" not in st["flags"] \
                and self.cycle >= 3:
            st["flags"]["ask-how"] = st["day"]
            self.ask("q_how", MEAL["ask_how"])
        st["meal"]["routine_blocked"] = routine_blocked or bool(st["pending"])
        if not asked and not mood["lines"] and not st["pending"]:
            self.meal_beat()
        if not st["pending"]:
            self.say(self.meal_hint())

    def meal_hint(self):
        return MEAL["hint"] if len(self.st["meals_done"]) <= 4 else MEAL["hint_short"]

    def reads_her(self, at_least, ratio):
        """是不是一直在读她今天的样子：读对的次数够多，而且占她有状态的饭的不少。"""
        ratio *= 0.75   # 0.5 起放宽：读错现在有体感了，读对的门槛不必那么高
        st = self.st
        u, n = st.get("understood", 0), st.get("mood_meals", 0)
        return u >= at_least and u >= ratio * n

    def ask(self, qid, text=None):
        st = self.st
        st["pending"] = "ask"
        st["ask"] = qid
        if text:
            self.say("❓ " + self.fmt(text))
        for i, o in enumerate(ASKS[qid]["opts"], 1):
            self.say("  %d. %s" % (i, self.fmt(o["t"])))
        self.say("（choose <编号> 回答她）")

    def answer(self, k):
        st = self.st
        q = ASKS[st["ask"]]
        if not 1 <= k <= len(q["opts"]):
            return "choose <编号>（1~%d）" % len(q["opts"])
        o = q["opts"][k - 1]
        st["pending"], st["ask"] = None, None
        for key in ("fam", "safe"):
            if o.get(key):
                self.her(key, o[key])
        for key in ("near", "candor", "past"):
            if o.get(key):
                self.t(key, o[key])
        if o.get("understood"):
            st["understood"] = st.get("understood", 0) + o["understood"]
        if o.get("pwr"):
            st["pwr"] = clamp(st["pwr"] + o["pwr"], 0, 100)
        if o.get("flag"):
            st["flags"][o["flag"]] = st["day"]
        if o.get("stay"):
            st["flags"]["stayed-night"] = st["day"]
        if o.get("wake"):
            st["flags"]["wake-early"] = st["day"]
        if o.get("optimal"):
            st["optimal"] = st.get("optimal", 0) + 1
        if o.get("skipmeal"):
            key = self.slot(MEAL_HOURS[1])
            if key not in st["meals_done"]:
                st["meals_done"].append(key)
        if o.get("j"):
            self.j(o["j"], auto=True)
        L = [self.fmt(o.get("r_grief") if o.get("r_grief") and "knows-grief" in st["flags"] else o["r"])]
        if not st["meal"] and (o.get("loc") or o.get("hours")):
            if o.get("loc"):
                st["loc"] = o["loc"]
                if o["loc"] not in st["locs"]:
                    st["locs"].append(o["loc"])
            if o.get("hours"):
                self.advance(o["hours"])
            L.append("（现在是 %02d:00，你在【%s】。）" % (st["h"], LOCS[st["loc"]]["name"]))
        if st["meal"]:
            st["meal"]["acted"] = True
            if o.get("end"):
                L += self.meal_delta()
                self.end_meal(silent=True)
                if o.get("loc"):
                    st["loc"] = o["loc"]
                    if o["loc"] not in st["locs"]:
                        st["locs"].append(o["loc"])
                self.advance(2)
                L.append("（现在是 %02d:00，你在【%s】。）" % (st["h"], LOCS[st["loc"]]["name"]))
            else:
                L.append(self.meal_hint())
        return "\n".join(L)

    def day_event(self):
        """白天的小事：每天最多一件，在对的时间、对的地方发生。"""
        st = self.st
        if st["ending"] or st["pending"] or st["meal"] or st["flags"].get("dayev") == st["day"]:
            return None
        for ev in DAY_EVENTS:
            if ev["id"] in st["flags"] or not ev["cmin"] <= self.cycle <= ev.get("cmax", CYCLES):
                continue
            if not ev["hmin"] <= st["h"] <= ev["hmax"]:
                continue
            if ev.get("locs") and st["loc"] not in ev["locs"]:
                continue
            if ev.get("group") and "group-" + ev["group"] in st["flags"]:
                continue
            if self.cond_ok(ev.get("cond")):
                return ev
        return None

    def maybe_day_event(self):
        ev = self.day_event()
        if not ev:
            return
        st = self.st
        st["flags"][ev["id"]] = st["day"]
        st["flags"]["dayev"] = st["day"]
        if ev.get("group"):
            st["flags"]["group-" + ev["group"]] = st["day"]
        self.say("", "✧ " + self.fmt(ev["text"]))
        if ev.get("ask"):
            self.ask(ev["ask"])

    def meal_moment(self):
        st = self.st
        slot = "am" if st["h"] in (MEAL_HOURS[0], MEAL_HOURS[0] + 1) else "pm"
        for mo in sorted(MOMENTS, key=lambda x: not x.get("prio")):
            if mo["id"] in st["flags"]:
                continue
            if "cmin" in mo:
                if not mo["cmin"] <= self.cycle <= mo.get("cmax", CYCLES):
                    continue
                if mo.get("group") and "group-" + mo["group"] in st["flags"]:
                    continue
            elif mo["cycle"] != self.cycle or self.cday < mo.get("cday", 1):
                continue
            if mo.get("slot") not in (None, slot) or not self.cond_ok(mo.get("cond")):
                continue
            st["flags"][mo["id"]] = st["day"]
            if "？" in mo["text"] and not mo.get("ask") and st["meal"]:
                st["meal"]["open"] = True
            if mo.get("group"):
                st["flags"]["group-" + mo["group"]] = st["day"]
            if mo.get("flag"):
                st["flags"][mo["flag"]] = st["day"]
            self.say("✦ " + self.fmt(self.variant(mo)))
            for k in ("fam", "safe"):
                if mo.get(k):
                    self.her(k, mo[k])
            if mo.get("near"):
                self.t("near", mo["near"])
            for line in self.learn(mo.get("unlock", []), mo.get("fact")):
                self.say(line)
            if mo.get("j"):
                self.j(mo["j"], auto=True)
            if mo.get("ask"):
                self.ask(mo["ask"])
            return True
        return False

    def meal_beat(self):
        """没有饭桌小事的那几顿：她的一个小动作，按熟悉感挑。"""
        st = self.st
        r = self.rng()
        go = r.random() < 0.6
        self.save_rng(r)
        if not go:
            return
        tier = "hi" if st["fam"] >= 60 else ("mid" if st["fam"] >= 30 else "lo")
        lines = MEAL["beats"][tier]
        last = st["flags"].get("lastbeat")
        r = self.rng()
        line = r.choice([x for x in lines if x != last] or lines)
        self.save_rng(r)
        st["flags"]["lastbeat"] = line
        self.say(self.fmt(line))

    def fam_cap(self):
        return min(100, FAM_BASE + FAM_PER_CYCLE * self.cycle)

    def meal_delta(self):
        """吃完时的一句：这顿饭让她有什么变化。不给数字，只给方向。"""
        st, m = self.st, self.st["meal"]
        if not m:
            return []
        L = []
        ds = self.level("safe") - m["safe0"]
        if ds > 0:
            L.append(MEAL["delta"]["safe_up"])
        elif ds < 0:
            L.append(MEAL["delta"]["safe_down"])
        if self.level("fam") > m["fam0"]:
            L.append(MEAL["delta"]["fam_up"])
        elif st["fam"] >= self.fam_cap() and not m["cap0"] and self.cycle < CYCLES and st["fam"] < 100 \
                and "cap-told" not in st["flags"]:
            st["flags"]["cap-told"] = st["day"]
            L.append(MEAL["delta"]["fam_cap"])
        return ["（%s）" % x for x in L]

    def end_meal(self, silent=False):
        m = self.st["meal"]
        if not m:
            return
        self.st["meal"] = None
        if not silent:
            self.say(self.pick_by_cycle(MEAL["end"]))

    def pick_fresh(self, lines):
        """同一个周期里抽过的先不抽；整局用过的也尽量避开。"""
        if isinstance(lines, str):
            return lines
        cu = self.st["cyc"].setdefault("fresh", [])
        used = self.st.setdefault("used", [])
        choices = [x for x in lines if x not in cu and x not in used] or \
                  [x for x in lines if x not in cu]
        if not choices:
            return None
        r = self.rng()
        line = r.choice(choices)
        self.save_rng(r)
        cu.append(line)
        if line not in used:
            used.append(line)
            del used[:-400]
        return line

    def pick_by_cycle(self, lines):
        """lines 是字符串或列表；列表按周期往后挑，并避开上一句。"""
        if isinstance(lines, str):
            return lines
        pool = lines[: min(len(lines), 1 + self.cycle * 2)]
        last = self.st["flags"].get("lastline")
        used = self.st.setdefault("used", [])
        choices = [x for x in pool if x not in used] or [x for x in pool if x != last] or pool
        r = self.rng()
        line = r.choice(choices)
        self.save_rng(r)
        self.st["flags"]["lastline"] = line
        if line not in used:
            used.append(line)
            del used[:-400]
        return line

    def need_meal(self):
        if not self.st["meal"]:
            return Fail("现在不是吃饭的时候，或者你不在食堂舱。（饭点 07:00、19:00）")
        return None

    def her(self, key, d):
        """她的熟悉感 / 安心感。到了高位，再往上涨就慢一半。"""
        v = self.st[key]
        if d > 0 and v >= 70:
            d = max(1, d // 2)
        top = 100
        if key == "fam":
            # 熟悉感是一个周期一个周期攒出来的：每个周期有上限
            top = self.fam_cap()
            if d > 0 and v >= top:
                return
        self.st[key] = clamp(v + d, 0, top if d > 0 else 100)

    def t(self, key, d):
        self.st["t"][key] = clamp(self.st["t"][key] + d)

    # ── 结局 ──────────────────────────────────
    def start_final(self):
        st = self.st
        st["loc"] = "mess"
        st["meal"] = None
        st["pending"] = "final"
        self.say(self.fmt(FINAL["text"]))
        for i, o in enumerate(self.final_opts(), 1):
            self.say("  %d. %s" % (i, o))
        self.say("（用 choose <编号> 做决定）")

    def final_opts(self):
        opts = list(FINAL["opts"])
        if "knows-grief" in self.st["flags"] and len(self.st.get("given", [])) >= 5:
            opts.append(FINAL["keep"])
        return opts

    def story_progress(self):
        story = [e for e in ARCHIVE if e.get("story")]
        return sum(1 for e in story if e["id"] in self.st["read"]) / max(1, len(story))

    def decide_ending(self, k):
        """返回 (结局, 选项)。读了几乎全部剧情、又一直照着过去做 → 一模一样；否则看她现在的状态。"""
        st, t = self.st, self.st["t"]
        if k == 4:
            return "keep", None
        if self.story_progress() >= 0.8 and t["past"] >= 30 and not self.reads_her(7, 0.8):
            return "same", k
        if k == 1:
            ok = st["safe"] >= 60
        elif k == 2:
            ok = st["safe"] >= 65 and t["near"] >= 30
        else:
            ok = st["safe"] >= 50 and t["near"] >= 30
        if not ok and self.story_progress() >= 0.8 and t["candor"] <= 0:
            st["flags"]["same-record"] = st["day"]
            return "same", k
        return ("choose" if ok else "fine"), k

    def finish(self, key, k=None):
        st = self.st
        st["ending"] = key
        st["pending"] = None
        tk = "samer" if key == "same" and "same-record" in st["flags"] else key
        text = ENDINGS.get("%s%s" % (tk, k or ""), ENDINGS.get(tk))
        text = text.replace("{progress}", "%.1f%%" % (self.progress() * 100))
        self.say(self.fmt(text))
        if key in ("choose", "fine"):
            u = st.get("understood", 0)
            if self.reads_her(7, 0.6):
                self.say(self.fmt(ENDINGS["understood_hi"]))
            elif u <= 2 or u < 0.3 * st.get("mood_meals", 0):
                self.say(self.fmt(ENDINGS["understood_lo"]))
            after = ENDINGS.get("after_%s%s" % (key, k or ""))
            if after:
                self.say(self.fmt(after))
        self.j(ENDINGS["j_" + tk], auto=True)
        if key == "choose" and st["t"]["candor"] >= TRUST_CANDOR:
            self.say(self.fmt(ENDINGS["candor_hi"]))
        if "handoff" in st["flags"]:
            self.say(self.fmt(HANDOFF["end_choose" if key == "choose" else "end_other"]))
        mine = [e["t"] for e in st["journal"] if e["me"]][-4:]
        # 她的便签：权重高的（关键线索）优先，其次最近的
        kept = [n for n in st["notes"] if n not in st.get("given", [])]
        key_notes = [n for n in kept if NOTES[n].get("fact")]
        rest = [n for n in kept if n not in key_notes]
        hers = [NOTES[n]["text"] for n in (key_notes[-2:] + rest[-1:])][:3]
        if mine or hers:
            self.say("", "—— 留下来的 ——")
            if mine:
                self.say("【你写下的】")
                self.say(*["  " + x for x in mine])
            if hers:
                self.say("【她写下的，还在你这里】")
                for x in st.get("spoken", []):
                    if x.get("written"):
                        self.say("  他说：“%s”。先记下来。下次醒来要看。" % x["t"])
                for h in hers:
                    self.say(*["  " + x for x in self.fmt(h).splitlines()])
                    self.say("")
        meals = sum(1 for e in st["meals_done"]) - sum(1 for e in st["journal"] if e["t"] == MEAL["missed_j"])
        story = [e for e in ARCHIVE if e.get("story")]
        self.say("", "（这一局：一起吃了 %d 顿饭，读了 %d/%d 条剧情记录，找到她的 %d 张便签%s，读对了她 %d 次。）"
                 % (meals, sum(1 for e in story if e["id"] in st["read"]), len(story), len(st["notes"]),
                    "（还给她 %d 张）" % len(st["given"]) if st.get("given") else "",
                    st.get("understood", 0)))
        self.say("（游戏结束。journal、notes、archive 可以回看；new 重新开始。）")

    # ── 指令分发 ──────────────────────────────
    def run(self, line):
        parts = line.strip().split()
        if not parts:
            return ""
        c, arg = parts[0].lower(), parts[1:]
        if self.st["ending"] and ALIAS.get(c, c) not in READ_ONLY:
            return Fail("这段航程已经结束了。（journal、notes、archive 等可以回看；new 重新开始）")
        if self.st["pending"] and c not in ("choose", "status", "journal", "help", "words", "facts", "notes", "summary", "speak"):
            return Fail("她在等你回答。（choose <编号>）" if self.st["pending"] == "ask" else "先做决定。（choose <编号>）")
        if self.st["meal"] and ALIAS.get(c, c) not in MEAL_OK:
            return Fail("你还在饭桌上。先 finish（吃完）或 quiet（安静吃完），再去做别的。"
                        "（吃饭时能用：say · tell · do · give · nod · quiet · finish，以及各种查看）")
        fn = getattr(self, "c_" + ALIAS.get(c, c), None)
        if not fn:
            return Fail("没有这个指令。help 看看。")
        return fn(arg)

    # 状态与查看 ─────────────────────────────
    def c_help(self, arg):
        return HELP + "\nmeal — 去吃今天下一顿饭，途中遇到白天的小事会停；不会自动回答或休眠。"

    def c_status(self, arg):
        st, t = self.st, self.st["t"]
        L = ["【状态】第 %d 天 %02d:00 · 第 %d/%d 个清醒周期（本周期第 %d/%d 天）"
             % (st["day"], st["h"], self.cycle, CYCLES, self.cday, DAYS_PER_CYCLE),
             "你：%s　位置：%s　体力 %d/100　船上电力 %d（每晚生命维持 -%d，早上 +%d）"
             % (st["name"] or "（还没起名，name <名字>）", LOCS[st["loc"]]["name"],
                st["sta"], st["pwr"], LIFE_SUPPORT, REACTOR)]
        if st["items"]:
            L.append("随身：" + "、".join("%s×%d" % (ITEMS[k]["name"], n)
                                         for k, n in st["items"].items()))
        L += self.mood_lines()
        today = MOODS.get(st.get("mood", "normal"), {}).get("status")
        if today and "seen-mood-%d" % st["day"] in st["flags"]:
            L.append("· 她今天" + today)
        L += self.scales()
        mine = sum(1 for e in st["journal"] if e["me"])
        if mine:
            L.append("你的日志里有 %d 条你自己写的话。（journal）" % mine)
        return "\n".join(L)

    def mood_lines(self):
        st, t, S = self.st, self.st["t"], STATUS_TEXT
        L = []
        strongest = sorted(t.items(), key=lambda kv: -abs(kv[1]))
        for k, v in strongest[:2]:
            if abs(v) >= 20:
                L.append("· " + S[k + ("+" if v > 0 else "-")])
        if not L:
            L.append("· " + S["neutral"])
        lf, ls = self.level("fam"), self.level("safe")
        fam = "fam_hi" if lf >= 4 else ("fam_mid" if lf >= 2 else "fam_lo")
        safe = "safe_hi" if ls >= 4 else ("safe_mid" if ls >= 3 else "safe_lo")
        L.append("· " + self.fmt(S[fam]))
        L.append("· " + self.fmt(S[safe]))
        return L

    def scales(self):
        st = self.st

        def bar(n):
            return "●" * n + "○" * (5 - n)
        L = ["她熟悉你　%s" % bar(self.level("fam")),
             "她在你身边　%s" % bar(self.level("safe")),
             "你想靠近她　%s" % bar(self.level("near"))]
        if st["fam"] >= self.fam_cap() and st["fam"] < 100 and self.cycle < CYCLES:
            L.append("（这几天，她和你就熟到这儿了。）")
        return L

    def level(self, key):
        st = self.st
        v = st["t"]["near"] + 50 if key == "near" else st[key]
        return max(0, min(5, (v + 10) // 20))

    def c_map(self, arg):
        L = ["【迟光号】"]
        for k in self.st["locs"]:
            v = LOCS[k]
            mark = "✦" if k == self.st["loc"] else "·"
            need = v.get("need")
            lock = ""
            if need and not self.st["items"].get(need):
                lock = "（需要%s）" % ITEMS[need]["name"]
            L.append(" %s %s　%s　%s" % (mark, v["name"], k, lock))
        L.append("移动 1 小时。饭点 07:00、19:00 在食堂舱。")
        return "\n".join(L)

    def c_look(self, arg):
        loc = LOCS[self.st["loc"]]
        if not arg:
            objs = loc.get("objects", {})
            return loc["desc"] + ("\n（可以细看：%s）" % "、".join(objs) if objs else "")
        q = " ".join(arg)
        objs = loc.get("objects", {})
        ok = self.resolve(q, {k: dict(v, name=k) for k, v in objs.items()})
        if ok:
            o = objs[ok]
            ev = next((e for e in EVENTS if e["id"] == o.get("event")), None)
            if ev and ev["id"] not in self.st["flags"] and self.cond_ok(ev.get("cond")):
                return "\n".join(self.run_event(ev))
            L = ["【%s】%s" % (ok, self.fmt(o["text"]))] + self.learn(o.get("unlock", []))
            return "\n".join(L)
        k = self.resolve(q, ITEMS)
        if k and self.st["items"].get(k):
            return "【%s】%s" % (ITEMS[k]["name"], ITEMS[k]["desc"])
        k = self.resolve(q, LOCS)
        if k and k in self.st["locs"]:
            return "【%s】%s" % (LOCS[k]["name"], LOCS[k]["desc"])
        return "看不到这个。"

    def c_words(self, arg):
        if not self.st["words"]:
            return "你还没有记下什么关键词。她的反应、档案和便签会给你一些。"
        def mark(w):
            hit = any(w in e["kw"] for e in ARCHIVE)
            said = w in self.st["cyc"]["reacted"]
            return WORDS[w]["name"] + ("🔍" if hit else "") + ("·聊过" if said else "")
        return ("【你记下的关键词】\n " + "、".join(mark(w) for w in self.st["words"]) +
                "\n（🔍 = 档案里查得到；·聊过 = 这个周期已经和她聊过）\n"
                "（search <词> 查档案，%d 电 / 1 小时 / 最多 3 条；饭桌上 say <词> 提起）" % SEARCH_PWR)

    def c_facts(self, arg):
        if not self.st["facts"]:
            return "你还没有从过去里确认什么事。"
        L = ["【你知道的事】（饭桌上 tell <编号或名字> 告诉她）"]
        for i, f in enumerate(self.st["facts"], 1):
            L.append(" %d. %s　%s" % (i, FACTS[f]["name"], self.fmt(FACTS[f]["text"])))
        return "\n".join(L)

    def c_name(self, arg):
        if not arg:
            if self.st["name"]:
                return "你现在叫 %s。（name <新名字> 可以改）" % self.st["name"]
            return "name <名字> [{L_HE}/{L_SHE}]：给自己起个名字。她会这样叫你。"
        full, pron = self.split_pron(arg)
        if pron:
            self.st["mypron"] = pron
        n = full[:12]
        cut = "（名字最长 12 个字，后面的截掉了）" if len(full) > 12 else ""
        old = self.st["name"]
        self.st["name"] = n
        if old:
            return "你把名字改成了 %s。%s" % (n, cut)
        self.j("我给自己起名叫 %s。" % n, auto=True)
        tail = "" if self.st.get("pname") else "\n" + PERSONA["after_name"]
        return "名牌上写着：%s。%s%s" % (n, cut, tail)

    def c_partner(self, arg):
        st = self.st
        if not arg:
            return PERSONA["show"].replace("{pname}", st.get("pname") or "温禾")
        full, pron = self.split_pron(arg)
        if full in PERSONA["pron"]:
            full, pron = "", full.replace("TA", "ta")
        if pron:
            st["ppron"] = pron
        if full:
            if len(full) > 8:
                return Fail("她的名字最长 8 个字。")
            st["pname"] = full
        # 直接拼，不经过替换：这一句本身就是在说名字和称呼
        p = st.get("ppron", "她")
        return "好。从现在起，%s叫%s。" % (p, st.get("pname") or "温禾")

    # 行动 ───────────────────────────────────
    def c_goto(self, arg):
        if not arg:
            return "goto <地点>（map 看地点）"
        k = self.resolve(" ".join(arg), LOCS)
        if not k or k not in self.st["locs"]:
            return Fail("船上没有这个地方，或者你还不知道它在哪。")
        if k == self.st["loc"]:
            return "你就在这里。"
        need = LOCS[k].get("need")
        if need and not self.st["items"].get(need):
            return Fail("那里太冷了，进不去。需要%s。" % ITEMS[need]["name"])
        self.st["loc"] = k
        self.st["sta"] = clamp(self.st["sta"] - MOVE_STA, 0, 100)
        self.advance(1)
        seen = "seen-" + k
        if seen in self.st["flags"]:
            return "来到【%s】。" % LOCS[k]["name"]
        self.st["flags"][seen] = 1
        return "来到【%s】。%s" % (LOCS[k]["name"], LOCS[k]["desc"])

    def next_meal(self):
        st = self.st
        for d in (0, 1):
            for mh in MEAL_HOURS:
                if (d or st["h"] <= mh) and "%d-%d" % (st["day"] + d, mh) not in st["meals_done"]:
                    return (mh - st["h"]) % 24 if (d or st["h"] < mh) else 0, mh
        return None

    def c_meal(self, arg):
        """到达当天下一顿饭；保留时间、移动体力和事件中断，不代替玩家吃饭。"""
        st = self.st
        if arg:
            return Fail("meal 不带参数。")
        travel = int(st["loc"] != "mess")
        for mh in MEAL_HOURS:
            if self.slot(mh) not in st["meals_done"] and st["h"] + travel <= mh + 1:
                break
        else:
            return Fail("今天没有赶得上的下一顿饭了。晚上仍需要自己回宿舍、睡觉或休眠。")
        depart = max(st["h"], mh - travel)
        while st["h"] < depart:
            self.advance(1)
            if self.day_event():
                return Fail("路上的时间先停在这里。")
        if travel:
            result = self.c_goto(["mess"])
            if isinstance(result, Fail):
                return result
            return result
        return "你在食堂舱等到了饭点。"

    def c_wait(self, arg):
        if arg and arg[0] in ("meal", "饭", "饭点", "吃饭"):
            nm = self.next_meal()
            if not nm:
                return Fail("没有下一顿饭了。")
            arg = [str(min(12, nm[0]))]
        try:
            n = int(arg[0]) if arg else 1
        except ValueError:
            return "wait <小时>（1~12），或 wait meal 等到下一顿饭"
        if n < 1:
            return "wait <小时>（1~12）"
        n = min(12, n)
        want = n
        stop = self.meal_ahead(n)
        away = self.st["loc"] != "mess"
        if stop is not None:
            # 不在食堂舱：提前一小时停，留出走过去的时间
            target = stop - 1 if away else stop
            n = max(0, target - self.st["h"])
        if not n:
            return Fail("现在就该去食堂舱了（%02d:00 的饭点）。没有等。" % stop)
        for i in range(n):
            self.advance(1)
            if self.day_event():
                if i + 1 < n:
                    stop, n = None, i + 1
                break
        msg = "你等了 %d 小时。现在第 %d 天 %02d:00。" % (n, self.st["day"], self.st["h"])
        if stop is not None and n < want:
            msg += ("（%02d:00 是饭点，她会在食堂舱。先停下了，goto mess 正好赶上。）" % stop
                    if away else "（在饭点停下了。）")
        else:
            nm = self.next_meal()
            if nm and 0 < nm[0] <= 12 and not self.st["meal"]:
                msg += "（下一顿饭 %02d:00，还有 %d 小时。）" % (nm[1], nm[0])
        return msg

    def c_explore(self, arg):
        n, stop = 1, set()
        for a in arg:
            if a.startswith("stop="):
                stop = set(a[5:].split(",")) if a[5:] else set()
            else:
                try:
                    n = int(a)
                except ValueError:
                    pass
        n = max(1, min(10, n))
        L = []
        for i in range(n):
            if self.st["sta"] < EXPLORE_STA:
                L.append("⛔ 体力不够了（%d）。回宿舍舱 sleep，或者等饭点。" % self.st["sta"])
                break
            soon = self.meal_soon(2)
            if soon is not None:
                L.append("（%02d:00 是饭点，她会在食堂舱。先停下了。）" % soon)
                break
            if n > 1:
                L.append("— 第 %d 次 —" % (i + 1))
            kind, lines = self.explore_once()
            L += lines
            if self.st["pending"] or kind in stop or self.st["meal"]:
                if kind in stop and i + 1 < n:
                    L.append("（找到了就停下。剩下 %d 次没有走。）" % (n - i - 1))
                break
            if self.final_due():
                break
            if self.st["loc"] == "mess" and self.st["h"] in MEAL_HOURS and \
                    self.slot() not in self.st["meals_done"]:
                L.append("（饭点到了，她端着两个杯子坐下了。）")
                break
        return "\n".join(L)

    def meal_ahead(self, hours):
        """接下来 hours 小时内还没吃的饭点（不管你在哪）。返回那个钟点。"""
        st = self.st
        if st["day"] > LAST_DAY:
            return None
        for mh in MEAL_HOURS:
            if st["h"] < mh <= st["h"] + hours and self.slot(mh) not in st["meals_done"]:
                return mh
        return None

    def meal_soon(self, hours):
        """接下来 hours 小时内有没赶上的饭点（且你不在食堂舱）？返回那个钟点。"""
        st = self.st
        if st["loc"] == "mess" or st["day"] > LAST_DAY:
            return None
        for mh in MEAL_HOURS:
            if st["h"] < mh <= st["h"] + hours and self.slot(mh) not in st["meals_done"]:
                return mh
        return None

    def explore_once(self):
        st = self.st
        loc = st["loc"]
        st["sta"] = clamp(st["sta"] - EXPLORE_STA, 0, 100)
        self.advance(2)
        if st["day"] == LAST_DAY and loc in FLAVOR_LAST and "last-" + loc not in st["flags"]:
            st["flags"]["last-" + loc] = 1
            return "flavor", [self.fmt(FLAVOR_LAST[loc])]
        r = self.rng()
        pool = []
        notes_here = [nid for nid, nv in NOTES.items()
                      if nv["loc"] == loc and nid not in st["notes"] and self.cond_ok(nv.get("cond"))]
        dry = st["flags"].get("dry-" + loc, 0)
        if notes_here and dry >= 2:
            # 连着两次在这里什么都没找到：下一次一定有一张她的便签
            st["flags"]["dry-" + loc] = 0
            self.save_rng(r)
            return "note", self.find_note(notes_here[0])
        for nid in notes_here:
            pool.append(("note", nid, NOTES[nid].get("w", 10)))
        for ev in EVENTS:
            if loc in ev["loc"] and self.cond_ok(ev.get("cond")) and \
                    st["cd"].get(ev["id"], -99) + ev.get("cd", 3) <= st["day"]:
                if ev.get("once") and ev["id"] in st["flags"]:
                    continue
                pool.append(("event", ev, ev.get("w", 10)))
        pool.append(("flavor", None, 14))
        tot = sum(w for _, _, w in pool)
        x = r.uniform(0, tot)
        pick = pool[-1]
        for p in pool:
            x -= p[2]
            if x <= 0:
                pick = p
                break
        self.save_rng(r)
        kind, obj, _ = pick
        st["flags"]["dry-" + loc] = 0 if kind != "flavor" else dry + 1
        if kind == "note":
            return "note", self.find_note(obj)
        if kind == "event":
            return "event", self.run_event(obj)
        lines = FLAVOR.get(loc, FLAVOR["_"])
        spent = not notes_here and not any(
            p[0] == "event" and p[1]["id"] not in st["cd"] for p in pool)
        last = st["flags"].get("flavor-" + loc)
        choices = [x for x in lines if x != last] or lines
        r = self.rng()
        line = r.choice(choices)
        self.save_rng(r)
        st["flags"]["flavor-" + loc] = line
        out = [self.fmt(line)]
        if spent and st["flags"].get("spent-" + loc) != st["day"]:
            st["flags"]["spent-" + loc] = st["day"]
            out.append(MEAL["explore_spent"])
        return "flavor", out

    def variant(self, v, key="text"):
        """v[key] 是默认文字；v["var"] 是 [[条件, 文字], ...]，取最后一条满足的。"""
        text = v[key]
        for cond, t in v.get("var", []):
            if self.cond_ok(cond):
                text = t
        return text

    def cond_ok(self, c):
        if not c:
            return True
        st = self.st
        if "flag" in c and c["flag"] not in st["flags"]:
            return False
        if "noflag" in c and c["noflag"] in st["flags"]:
            return False
        if "fact" in c and c["fact"] not in st["facts"]:
            return False
        if "item" in c and not st["items"].get(c["item"]):
            return False
        if "noitem" in c and st["items"].get(c["noitem"]):
            return False
        if "cycle" in c and self.cycle < c["cycle"]:
            return False
        if "maxcycle" in c and self.cycle > c["maxcycle"]:
            return False
        if "fam" in c and st["fam"] < c["fam"]:
            return False
        if "safe" in c and st["safe"] < c["safe"]:
            return False
        if "near" in c and st["t"]["near"] < c["near"]:
            return False
        if "any" in c and not any(f in st["flags"] for f in c["any"]):
            return False
        if "maxnear" in c and st["t"]["near"] > c["maxnear"]:
            return False
        if "minpast" in c and st["t"]["past"] < c["minpast"]:
            return False
        if "maxpast" in c and st["t"]["past"] > c["maxpast"]:
            return False
        if "notes" in c and len(st["notes"]) < c["notes"]:
            return False
        if c.get("reads") and not self.reads_her(5, 0.5):
            return False
        if "mincandor" in c and st["t"]["candor"] < c["mincandor"]:
            return False
        if "cday" in c and self.cday != c["cday"]:
            return False
        if "yesterday" in c and st["flags"].get(c["yesterday"]) != st["day"] - 1:
            return False
        if "after" in c and not (c["after"] in st["flags"] and st["flags"][c["after"]] < st["day"]):
            return False
        if "optimal" in c and st.get("optimal", 0) < c["optimal"]:
            return False
        return True

    def run_event(self, ev):
        st = self.st
        st["cd"][ev["id"]] = st["day"]
        st["flags"][ev["id"]] = st["day"]
        L = ["❗ " + self.fmt(ev["text"])]
        for k, n in ev.get("gain", {}).items():
            st["items"][k] = st["items"].get(k, 0) + n
            L.append("获得：%s×%d" % (ITEMS[k]["name"], n))
        if ev.get("pwr"):
            st["pwr"] = clamp(st["pwr"] + ev["pwr"], 0, 100)
        if ev.get("sta"):
            st["sta"] = clamp(st["sta"] + ev["sta"], 0, 100)
        if ev.get("flag"):
            st["flags"][ev["flag"]] = st["day"]
        if ev.get("unlock_loc") and ev["unlock_loc"] not in st["locs"]:
            st["locs"].append(ev["unlock_loc"])
            L.append("🗺️ 新地点：【%s %s】" % (LOCS[ev["unlock_loc"]]["name"], ev["unlock_loc"]))
        L += self.learn(ev.get("unlock", []), ev.get("fact"))
        if ev.get("j"):
            self.j(ev["j"], auto=True)
        return L

    def find_note(self, nid):
        st = self.st
        st["notes"].append(nid)
        nv = NOTES[nid]
        self.t("near", 2)
        L = ["📝 你找到一张她的便签（#%d）：" % len(st["notes"])]
        L += ["　" + x for x in self.fmt(nv["text"]).splitlines()]
        if nv.get("unlock_loc") and nv["unlock_loc"] not in st["locs"]:
            st["locs"].append(nv["unlock_loc"])
            L.append("🗺️ 新地点：【%s %s】" % (LOCS[nv["unlock_loc"]]["name"], nv["unlock_loc"]))
        L += self.learn(nv.get("unlock", []), nv.get("fact"))
        if len(st["notes"]) == 1:
            L.append("（她把想记住的写在便签上。你也可以写点什么：journal add <想写的话>）")
        return L

    def learn(self, words, fact=None):
        st, L = self.st, []
        new = [w for w in words if w not in st["words"]]
        st["words"] += new
        if new:
            L.append("🔑 记下关键词：" + "、".join(WORDS[w]["name"] for w in new))
        if fact and fact not in st["facts"]:
            st["facts"].append(fact)
            L.append("📌 你确认了一件事：%s（facts）" % FACTS[fact]["name"])
            if FACTS[fact].get("act"):
                L.append("　（饭桌上多了一件可以做的事：%s）" % ACTS[FACTS[fact]["act"]]["name"])
        return L

    @staticmethod
    def pick_index(q, seq):
        """q 是编号时：合法返回元素，不合法返回 False；不是编号返回 None。"""
        try:
            i = int(q)
        except ValueError:
            return None
        return seq[i - 1] if 1 <= i <= len(seq) else False

    def c_notes(self, arg):
        written = [x for x in self.st.get("spoken", []) if x.get("written")]
        if not self.st["notes"]:
            if written:
                return "\n".join(["【她记下的你说的话】"] + ["　他说：“%s”" % x["t"] for x in written])
            return "你还没找到她的便签。她不写日志，便签散在船里各处。"
        if arg:
            nid = self.pick_index(arg[0], self.st["notes"])
            if not nid:
                return Fail("没有这张。notes 看列表。")
            i = int(arg[0])
            return "📝 #%d\n" % i + self.fmt(NOTES[nid]["text"])
        L = ["【她的便签】%d 张（notes <编号> 重读）" % len(self.st["notes"])]
        given = self.st.get("given", [])
        for i, nid in enumerate(self.st["notes"], 1):
            L.append(" #%d %s……%s" % (i, self.fmt(NOTES[nid]["text"]).splitlines()[0][:18],
                                      "（已还给她）" if nid in given else ""))
        if len(self.st["notes"]) > len(given):
            rest = len(self.st["notes"]) - len(given)
            if "n_to5" in self.st["notes"] and rest >= 3:
                L.append("（饭桌上 give <编号> 还一张；give 全部，剩下的 %d 张一次还给她）" % rest)
            else:
                L.append("（饭桌上 give <编号> 可以把一张还给她）")
        if written:
            L.append("【她记下的你说的话】")
            L += ["　他说：“%s”" % x["t"] for x in written]
        return "\n".join(L)

    c_read = c_notes

    def c_sleep(self, arg):
        st = self.st
        if st["loc"] != "quarters":
            return Fail("要回宿舍舱才能睡。")
        if self.cday == DAYS_PER_CYCLE and st["h"] >= 6:
            if st["h"] < MEAL_HOURS[1] + 1:
                return Fail("今晚要进休眠舱。休眠舱在晚饭后才开放（20:00 以后）。")
            return self.hibernate()
        if 6 <= st["h"] < 20 and st["sta"] > 30:
            return Fail("还不困。（20:00 以后，或者体力低于 30 才能睡）")
        hours = (30 - st["h"]) % 24 or 24
        self.end_meal()
        self.advance(hours)
        st["sta"] = 70 if st["cold"] else 100
        msg = "你睡到第 %d 天 06:00。" % st["day"]
        if st["flags"].get("wake-early") == st["day"] - 1:
            msg += "\n" + self.fmt(MEAL["wake_early"])
        if st["cold"]:
            msg += "夜里电力不够，船舱很冷，没睡好。"
        return msg

    def hibernate(self):
        st = self.st
        self.end_meal()
        st["day"] += 1
        st["h"] = 6
        st["loc"] = "quarters"
        st["sta"] = 100
        st["cold"] = False
        before = dict(st["t"])
        for k in st["t"]:
            st["t"][k] = int(st["t"][k] * 0.6)
        # 醒来：熟悉感往上走一点；安心感往中间回落——又要重新认识一次
        st["fam"] = clamp(st["fam"] + 6, 0, 100)
        st["safe"] = int(50 + (st["safe"] - 50) * 0.7)
        st["pwr"] = clamp(st["pwr"] + 20, 0, 100)
        self.morning()
        self.new_cycle_state()
        self.fade_routine()
        if st["flags"].get("stayed-lastnight") == st["day"] - 1:
            L = [self.fmt(MEAL["stayed_lastnight"]), ""]
        elif st["flags"].get("stayed-night") in (st["day"], st["day"] - 1):
            L = ["💤 她已经睡着了。你躺进自己的休眠舱，盖子合上之前，又往她那边看了一眼。", ""]
        else:
            L = ["💤 你和她各自躺进休眠舱。盖子合上之前，她隔着两米朝你点了点头。", ""]
        L += [self.fmt(x) for x in WAKE["common"]]
        drop = sum(abs(before[k]) - abs(st["t"][k]) for k in before)
        if drop >= 10:
            L.append(self.fmt(WAKE["drop"]))
        L.append(self.fmt(WAKE["cycles"].get(str(self.cycle), WAKE["cycles"]["_"])))
        self.j("第 %d 次醒来。" % self.cycle, auto=True)
        return "\n".join(L)

    def c_search(self, arg):
        st = self.st
        if st["loc"] != "archive":
            return "档案要在档案舱查。"
        if not arg:
            return "search <词>。不知道查什么？words 看看你记下的关键词。"
        if st["pwr"] < SEARCH_PWR:
            return Fail("电力不够，档案终端开不起来。")
        q = " ".join(arg).strip().lower()
        wid = self.resolve(q, WORDS)
        match = [e for e in ARCHIVE if (q in e["kw"] or (wid and wid in e["kw"]))
                 and (not e.get("after") or e["after"] in st["read"])]
        if match and all(e["id"] in st["read"] for e in match):
            return "检索“%s”：相关的 %d 条记录你都读过了。（没有消耗电力）" % (" ".join(arg), len(match))
        if not match:
            if wid and wid in st["words"]:
                return ("检索“%s”：档案里没有和它直接相关的记录。（没有消耗电力）\n"
                        "这个词更适合在饭桌上提。" % " ".join(arg))
            return ("检索“%s”：没有结果。（没有消耗电力）\n"
                    "（试试 words 里带 🔍 的词，或者她最近在饭桌上、便签里提过的东西。）" % " ".join(arg))
        st["pwr"] -= SEARCH_PWR
        st["sta"] = clamp(st["sta"] - SEARCH_STA, 0, 100)
        self.advance(1)
        dark = st["pwr"] <= 0 or st["cold"]
        hits = [e for e in ARCHIVE if e["id"] not in st["read"] and
                (q in e["kw"] or (wid and wid in e["kw"])) and (not e.get("after") or e["after"] in st["read"])]
        if not hits:
            seen = any(q in e["kw"] or (wid and wid in e["kw"]) for e in ARCHIVE)
            return "检索“%s”：%s" % (" ".join(arg), "相关记录都读过了。" if seen else "没有结果。")
        r = self.rng()
        story = [e for e in hits if e.get("story")]
        hidden = [e for e in hits if e.get("hidden")]
        filler = [e for e in hits if not e.get("story") and not e.get("hidden")]
        r.shuffle(filler)
        pick = (story + hidden + filler)[:3]
        self.save_rng(r)
        n_story = sum(1 for e in pick if e.get("story") or e.get("hidden"))
        L = ["检索“%s”：%d 条未读，显示 %d 条%s。（电力 -%d，1 小时）"
             % (" ".join(arg), len(hits), len(pick),
                "，其中 %d 条不是例行记录" % n_story if n_story else "，都是例行记录", SEARCH_PWR)]
        for e in pick:
            st["read"].append(e["id"])
            st["cyc"]["reads"] += 1 if e.get("story") else 0
            self.t("past", 2 if e.get("story") else 1)
            tag = "🎙 录音" if e["kind"] == "rec" else "📡 通讯"
            L.append("")
            L.append("%s %s" % (tag, e["head"]))
            L += ["　" + x for x in self.fmt(e["text"]).splitlines()]
            L += self.learn(e.get("unlock", []), e.get("fact"))
            if e.get("flag"):
                st["flags"].setdefault(e["flag"], st["day"])
        if dark:
            L.append("（终端闪了一下。电力见底了，今晚船舱会冷。）")
        return "\n".join(L)

    def c_timeline(self, arg):
        st = self.st
        if st["loc"] != "archive":
            return "工作日志要在档案舱看。"
        try:
            m = int(arg[0])
        except (ValueError, IndexError):
            marks = []
            for i in range(1, 25):
                tl = TIMELINE[str(i)]
                busy = tl.get("unlock") or not tl["text"].startswith("例行")
                marks.append("%d%s%s" % (i, "✦" if busy else "", "✓" if i in st["months"] else ""))
            return ("timeline <月份 1~24>。这是你上一段航程的工作日志。\n " + " ".join(marks) +
                    "\n（✦ = 那个月不只是例行；✓ = 看过）")
        if str(m) not in TIMELINE:
            return Fail("没有这个月的日志。（1~24）")
        if st["pwr"] < TIMELINE_PWR:
            return Fail("电力不够。")
        st["pwr"] -= TIMELINE_PWR
        self.advance(1)
        first = m not in st["months"]
        if first:
            st["months"].append(m)
        tl = TIMELINE[str(m)]
        L = ["【工作日志 · 第 %d 个月】" % m] + ["　" + x for x in self.fmt(tl["text"]).splitlines()]
        if first:
            L += self.learn(tl.get("unlock", []), tl.get("fact"))
        return "\n".join(L)

    def c_archive(self, arg):
        st = self.st
        read = [e for e in ARCHIVE if e["id"] in st["read"]]
        if arg:
            if arg[0] == "all":
                show = read
            else:
                e = self.pick_index(arg[0], read)
                if not e:
                    return Fail("没有这一条。archive 看列表。")
                tag = "🎙 录音" if e["kind"] == "rec" else "📡 通讯"
                if e.get("flag"):
                    st["flags"].setdefault(e["flag"], st["day"])
                return "%s %s（重读，不耗电）\n" % (tag, e["head"]) + \
                    "\n".join("　" + x for x in self.fmt(e["text"]).splitlines())
        else:
            show = [e for e in read if e.get("story") or e.get("hidden")]
        n_story = sum(1 for e in ARCHIVE if e.get("story"))
        n_story_read = sum(1 for e in ARCHIVE if e.get("story") and e["id"] in st["read"])
        n_hidden = sum(1 for e in ARCHIVE if e.get("hidden") and e["id"] in st["read"])
        L = ["【档案】不是例行公事的记录：读过 %d/%d 条。例行记录读过 %d 条。工作日志看过 %d/24 个月。"
             % (n_story_read, n_story, len(st["read"]) - n_story_read - n_hidden, len(st["months"]))]
        for e in show:
            L.append(" %d. %s%s" % (read.index(e) + 1, e["head"],
                                    "" if e.get("story") or e.get("hidden") else "（例行）"))
        unread = [e for e in ARCHIVE if e.get("story") and e["id"] not in st["read"]]
        if unread and not (arg and arg[0] == "all"):
            L.append("还没读到的：" + "、".join(e["head"].split(" · ")[0] + "（???）" for e in unread))
        if show:
            missing = sum(1 for e in ARCHIVE if e.get("story") and e["id"] not in st["read"])
            if missing:
                L.append("（还有 %d 条不是例行的记录没读到。）" % missing)
            L.append("（archive <编号> 重读，不耗电；archive all 连例行记录一起列出）")
        return "\n".join(L)

    def c_calibrate(self, arg):
        st = self.st
        if st["loc"] != "bridge":
            return Fail("航线校准要在舰桥做。")
        key = "cal-%d" % st["day"]
        if key in st["flags"]:
            return Fail("今天已经校准过了。")
        if st["pwr"] >= 100:
            return "电力是满的，今天不用校准。"
        st["flags"][key] = 1
        st["pwr"] = clamp(st["pwr"] + 8, 0, 100)
        self.advance(1)
        return self.fmt(self.pick_by_cycle(MISC["calibrate"])) + "（电力 +8）"

    # 饭桌上的事 ─────────────────────────────
    def c_say(self, arg):
        e = self.need_meal()
        if e:
            return e
        m, st = self.st["meal"], self.st
        if not arg:
            return "say <词>：提起一个词或一样东西，看她的反应。"
        q = " ".join(arg)
        wid = self.resolve(q, WORDS)
        if wid and WORDS[wid].get("react") and wid in st["cyc"]["reacted"] and wid != "restart":
            # 这个周期聊过的话题：给一句短回应，不占次数，也不加数值
            m["acted"] = True
            again = WORDS[wid].get("again")
            k = "again-" + wid
            if again and k not in st["cyc"]:
                st["cyc"][k] = True
                return self.fmt(again)
            used = st["cyc"].setdefault("again-used", [])
            pool = [x for x in MEAL["said_again"] if x not in used] or MEAL["said_again"]
            line = pool[(st["day"] + len(used)) % len(pool)]
            used.append(line)
            return self.fmt(line)
        known = wid and WORDS[wid].get("react")
        if not known:
            m["unknown"] += 1
            if m["unknown"] > 3:
                return "她看着你，等你想好要说什么。（这顿饭试了好几个词了；words 看看你记下的关键词）"
            r = self.rng()
            line = self.fmt(r.choice(FLAT_REPLIES)).replace("{q}", q)
            self.save_rng(r)
            return line + "\n" + MEAL["unknown_hint"]
        if m["says"] >= MAX_SAYS:
            return "这顿饭已经说了不少了。（每顿最多提起 %d 个新话题；聊过的话题不算）" % MAX_SAYS
        m["says"] += 1
        m["acted"] = True
        if wid == "restart" and st["day"] <= 8 and self.progress() < 0.05:
            self.finish("restart")
            return ""
        w = WORDS[wid]
        st["cyc"]["reacted"].append(wid)
        text = w["react"][0][1]
        for entry in w["react"]:
            need, line = entry[0], entry[1]
            if st["fam"] >= need and self.cycle >= (entry[2] if len(entry) > 2 else 1) and \
                    self.cond_ok(entry[3] if len(entry) > 3 else None):
                text = line
        used = st.setdefault("used", [])
        if text in used and w.get("later"):
            text = self.pick_fresh(w["later"]) or text
        elif text not in used:
            used.append(text)
        self.her("fam", w.get("fam", 2))
        self.t("near", 1)
        L = [self.fmt(text)]
        if not m.get("said_mood"):
            m["said_mood"] = True
            mr = self.mood_react("say")
            if mr:
                L.append(mr)
        L += self.learn(w.get("unlock", []), w.get("fact"))
        if w.get("fam", 2) >= 3:
            L += self.excuse("you")
        return "\n".join(L)

    def excuse(self, who):
        """借口线：每个周期，她和你各给自己的靠近找一次理由。越往后越站不住。"""
        st = self.st
        key = "excuse_" + who
        if st["cyc"].get(key):
            return []
        line = EXCUSES[who].get(str(self.cycle))
        if not line:
            return []
        st["cyc"][key] = True
        L = [self.fmt(line)]
        if who == "her":
            L += self.learn(EXCUSES.get("unlock", []))
            if self.cycle == EXCUSES.get("drop_cycle") and "excuse-dropped" not in st["flags"]:
                st["flags"]["excuse-dropped"] = st["day"]
                self.j(EXCUSES["drop_j"], auto=True)
        return L

    def c_tell(self, arg):
        e = self.need_meal()
        if e:
            return e
        st, m = self.st, self.st["meal"]
        if not arg:
            return "tell <事>：把你知道的一件事告诉她。facts 看你知道什么。"
        if m["tells"] >= MAX_TELLS:
            return Fail("一顿饭说一件就够了。")
        q = " ".join(arg)
        fid = self.pick_index(q, st["facts"])
        if fid is False:
            return Fail("没有这个编号。facts 看你知道什么。")
        if fid is None:
            fid = self.resolve(q, {k: FACTS[k] for k in st["facts"]})
        if not fid:
            return Fail("你不确定这件事。facts 看你知道什么。")
        told = st["cyc"].setdefault("told", [])
        if fid in told:
            return Fail("这个周期你已经告诉过她这件事了。")
        told.append(fid)
        st["flags"]["told-" + fid] = st["day"]
        if sum(1 for f in st["flags"] if f.startswith("told-f_")) >= 2:
            st["flags"].setdefault("knows-past", st["day"])
        m["tells"] += 1
        m["acted"] = True
        st["cyc"]["tells"] += 1
        f = FACTS[fid]["tell"]
        trusted = st["t"]["candor"] >= TRUST_CANDOR
        self.her("fam", f.get("fam", 3))
        self.her("safe", 1 if trusted else f.get("safe", -2))
        self.t("candor", 6)
        self.t("past", 2)
        L = [self.fmt(f["text"])]
        if trusted and "tell-trusted" not in st["cyc"] and not FACTS[fid]["tell"].get("heavy"):
            st["cyc"]["tell-trusted"] = True
            L.append(self.fmt(MEAL["tell_trusted"]))
        if st["cyc"]["tells"] > TELLS_BEFORE_PRESSURE:
            self.her("safe", -6)
            L.append(self.fmt(MEAL["pressure"]))
        return "\n".join(L)

    def remember_routine(self, action):
        """只有实际做过的日常行为才形成习惯，同一天不重复计数。"""
        if action not in ("a_tea", "a_clean"):
            return
        st = self.st
        habits = st.setdefault("routines", {})
        habit = habits.setdefault(action, {"days": []})
        if st["day"] not in habit["days"]:
            habit["days"].append(st["day"])
            habit["days"] = habit["days"][-2:]
        if action == "a_tea":
            habits.pop("tea_gap", None)

    def fade_routine(self):
        """休眠让共同喝茶的默契变弱，收拾餐具的动作习惯仍然保留。"""
        habits = self.st.get("routines", {})
        tea = habits.get("a_tea", {})
        if len(tea.get("days", [])) >= 2:
            tea["days"] = tea["days"][-1:]
            habits["tea_gap"] = True

    def routine_lines(self):
        """只为没有主动选择动作的普通饭桌增加轻量日常；不改变关系数值。"""
        st, m = self.st, self.st["meal"]
        habits = st.get("routines", {})
        if not m or m.get("dos") or m.get("routine_blocked") or st.get("pending") or st.get("mood") != "normal":
            return []
        if habits.pop("tea_gap", False):
            return ["水壶响了。你们都没有伸手。过了一会儿，她问：“今天泡茶吗？”"]
        lines = []
        for action, line in (
            ("a_tea", "她把两个杯子拿过来，你顺手把茶泡好。谁都没有再问。"),
            ("a_clean", "你收碗，她擦桌子。两个人都没开口，桌面已经干净了。"),
        ):
            habit = habits.get(action, {})
            if len(habit.get("days", [])) >= 2 and habit.get("last_auto") != st["day"]:
                habit["last_auto"] = st["day"]
                lines.append(self.fmt(line))
        return lines

    def available_acts(self):
        acts = [a for a, v in ACTS.items() if v.get("base")]
        acts += [FACTS[f]["act"] for f in self.st["facts"] if FACTS[f].get("act")]
        return [a for a in acts if self.cond_ok(ACTS[a].get("cond"))]

    def c_do(self, arg):
        e = self.need_meal()
        st, m = self.st, self.st["meal"]
        acts = self.available_acts()
        if not arg:
            L = ["【能做的事】（do <名字>，每顿一件）"]
            for a in acts:
                src = "　← 从过去知道的" if ACTS[a].get("past", 0) > 0 else ""
                if ACTS[a].get("once") and st["cyc"]["acts"].get(a):
                    src += "（这个周期做过了）"
                L.append(" · %s%s" % (ACTS[a]["name"], src))
            if e:
                L.append(e)
            return "\n".join(L)
        if e:
            return e
        if m["dos"] >= MAX_DOS:
            return Fail("这顿饭已经做过一件事了。")
        a = self.resolve(" ".join(arg), {k: ACTS[k] for k in acts})
        if not a:
            return Fail("现在做不了这个。能做的有：" + "、".join(ACTS[x]["name"] for x in acts))
        if ACTS[a].get("once") and st["cyc"]["acts"].get(a):
            return Fail("这个周期已经一起做过了。下次醒来再说吧。")
        m["dos"] += 1
        m["acted"] = True
        m["did"] = a
        v = ACTS[a]
        used = st["cyc"]["acts"].get(a, 0)
        st["cyc"]["acts"][a] = used + 1
        k = 1 if used == 0 else 0.5
        self.t("near", int(v.get("near", 2) * k))
        self.t("past", int(v.get("past", 0) * k))
        self.her("safe", int(v.get("safe", 0) * k))
        self.her("fam", int(v.get("fam", 0) * k))
        st["flags"]["did-" + a] = st["day"]
        self.remember_routine(a)
        if used == 0:
            text = self.variant(v)
            seen = st.setdefault("used", [])
            if text in seen and "again" in v:
                text = self.pick_by_cycle(v["again"])
            elif text not in seen:
                seen.append(text)
        else:
            text = self.pick_by_cycle(v["again"]) if "again" in v else self.variant(v)
        L = [self.fmt(text)]
        mr = self.mood_react(a)
        if mr:
            L.append(mr)
        if v.get("near", 2) > 0:
            L += self.excuse("her")
        if v.get("goes"):
            # 一起去了别处：这顿饭就算吃完了，人也真的到了那里
            L += self.meal_delta()
            self.end_meal(silent=True)
            self.st["loc"] = v["goes"]
            if v["goes"] not in self.st["locs"]:
                self.st["locs"].append(v["goes"])
            self.advance(v.get("hours", 1))
            L.append("（你们在【%s】。这顿饭就这样吃完了。）" % LOCS[v["goes"]]["name"])
        return "\n".join(L)

    def c_give(self, arg):
        e = self.need_meal()
        if e:
            return e
        st, m = self.st, self.st["meal"]
        if not st["notes"]:
            return Fail("你手里没有她的便签。")
        if not arg:
            return Fail("give <便签编号>：把她以前写的一张便签还给她。notes 看你手里有哪些。")
        if arg[0].lower() in ("all", "全部", "都", "所有", "剩下的"):
            return self.give_rest()
        nid = self.pick_index(arg[0], st["notes"])
        if not nid:
            return Fail("没有这张。notes 看列表。")
        given = st.setdefault("given", [])
        if nid in given:
            return Fail("这张已经还给她了。")
        if m.get("gave"):
            return Fail("一顿饭还一张就够了。")
        if m["dos"] >= MAX_DOS:
            return Fail("这顿饭已经做过一件事了。还便签也算一件，下顿再还吧。")
        m["gave"] = True
        m["dos"] += 1
        m["acted"] = True
        given.append(nid)
        L = []
        if "lied-notes" in st["flags"] and "lie-caught" not in st["flags"]:
            st["flags"]["lie-caught"] = st["day"]
            L.append(self.fmt(MEAL["give_after_lie"]))
            self.her("safe", -2)
        elif "knows-notes" not in st["flags"]:
            L.append(self.fmt(MEAL["give_first"]))
        st["flags"].setdefault("knows-notes", st["day"])
        L += ["　" + x for x in self.fmt(NOTES[nid]["text"]).splitlines()]
        back = NOTES[nid].get("back_grief") if "knows-grief" in st["flags"] else None
        back = back or NOTES[nid].get("back")
        if not back:
            tier = "hi" if st["fam"] >= 60 else ("mid" if st["fam"] >= 30 else "lo")
            back = MEAL["give_back"][tier]
        L.append(self.fmt(back))
        self.her("fam", 2)
        self.her("safe", 1)
        self.t("near", 1)
        self.t("candor", 3)
        if len(given) == len(st["notes"]) >= 10 and "gave-all" not in st["flags"]:
            st["flags"]["gave-all"] = st["day"]
            L.append(self.fmt(MEAL["give_all"]))
        if len(given) == 1:
            self.j("我把她的一张便签还给了她。", auto=True)
        return "\n".join(L)

    def give_rest(self):
        """便签里她说过“要是哪天你都还给我”。拿到那一张以后，可以一次还完。"""
        st, m = self.st, self.st["meal"]
        given = st.setdefault("given", [])
        rest = [n for n in st["notes"] if n not in given]
        if "n_to5" not in st["notes"]:
            return Fail("一张一张还吧：give <便签编号>。")
        if not rest:
            return Fail("你手里的便签都还给她了。")
        if m.get("gave") or m["dos"] >= MAX_DOS:
            return Fail("这顿饭已经做过一件事了。下顿再还吧。")
        if len(rest) < 3:
            return Fail(self.fmt(MEAL["give_rest_none"]))
        m["gave"] = True
        m["dos"] += 1
        m["acted"] = True
        given += rest
        st["flags"].setdefault("knows-notes", st["day"])
        st["flags"]["gave-rest"] = st["day"]
        L = [self.fmt(MEAL["give_rest"]).replace("{n}", str(len(rest)))]
        self.her("fam", 4)
        self.her("safe", 2)
        self.t("near", 2)
        self.t("candor", 6)
        if len(given) >= 10 and "gave-all" not in st["flags"]:
            st["flags"]["gave-all"] = st["day"]
            L.append(self.fmt(MEAL["give_all"]))
        self.j("我把手里剩下的便签都还给了她。", auto=True)
        return "\n".join(L)

    def c_speak(self, arg):
        st = self.st
        if st["pending"] != "final":
            e = self.need_meal()
            if e:
                return e
        if not arg:
            return Fail("speak <想说的话>：把一句话原样说给她听。每顿饭一次。")
        m = st["meal"] or {}
        if m.get("spoke") or st.get("spoke_final") and st["pending"] == "final":
            return Fail("这顿饭已经说过了。")
        text = " ".join(arg).strip().strip("“”\"")[:80]
        if st["meal"]:
            m["spoke"] = True
            m["acted"] = True
        else:
            st["spoke_final"] = True
        sp = st.setdefault("spoken", [])
        sp.append({"d": st["day"], "t": text})
        self.her("safe", 1)
        self.t("near", 1)
        self.t("candor", 1)
        L = ["你说：“%s”" % text]
        if "sit-q-open" in st["flags"] and "sit-q-answered" not in st["flags"]:
            st["flags"]["sit-q-answered"] = st["day"]
            same_day = st["flags"]["sit-q-open"] == st["day"]
            L.append(self.fmt(MEAL["speak_answered"][0] if same_day else MEAL["speak_sitq"]))
        elif st["pending"] == "final":
            L.append(self.fmt(MEAL["speak_final"]))
        elif m.get("open"):
            L.append(self.fmt(self.pick_by_cycle(MEAL["speak_answered"])))
        else:
            L.append(self.fmt(self.speak_reply(text)))
        return "\n".join(L)

    def speak_reply(self, text):
        """认词、认问句、认长短，再看她今天的状态。抽过的这个周期先不抽。"""
        st = self.st
        bare = text.rstrip("。！!…~～ ")
        n = len(bare)
        tries = [SPEAK["long"]] if n >= SPEAK["long_len"] else []
        for e in SPEAK["keys"]:
            kws = e["kw"] + ([st["pname"]] if "温禾" in e["kw"] and st.get("pname") else [])
            if any(k in text for k in kws):
                tries.append(e["lines"])
        if bare.endswith(("？", "?", "吗", "呢", "么")):
            tries.append(SPEAK["question"])
        if n <= SPEAK["short_len"]:
            tries.append(SPEAK["short"])
        tries.append(SPEAK["mood"].get(st.get("mood", "normal"), []))
        tries.append(MEAL["speak_listen"])
        for pool in tries:
            line = self.pick_fresh(pool) if pool else None
            if line:
                return line
        return self.pick_by_cycle(MEAL["speak_listen"])

    def c_bar(self, arg):
        if arg and arg[0] in ("off", "关"):
            self.st["nobar"] = True
            return "状态栏关了。bar on 打开；status 随时能看。"
        self.st["nobar"] = False
        return "状态栏开着。bar off 可以关掉。"

    def c_nod(self, arg):
        e = self.need_meal()
        if e:
            return e
        m = self.st["meal"]
        if m.get("nodded"):
            return "你已经应过她了。"
        m["nodded"] = True
        m["acted"] = True
        self.her("safe", 1)
        return self.fmt(self.pick_by_cycle(MEAL["nod"]))

    def c_quiet(self, arg):
        e = self.need_meal()
        if e:
            return e
        self.st["meal"]["acted"] = True
        self.t("candor", -2)
        self.her("safe", 1)
        mr = self.mood_react("quiet")
        line = mr or self.fmt(self.pick_by_cycle(MEAL["quiet"]))
        delta = self.meal_delta()
        self.end_meal(silent=True)
        self.advance(1)
        return "\n".join([line] + delta)

    def c_finish(self, arg):
        if not self.st["meal"]:
            if {self.slot(), self.slot(self.st["h"] - 1)} & set(self.st["meals_done"]):
                return "（这顿已经吃完了。）"
            return Fail("现在没在吃饭。")
        if not self.st["meal"]["acted"]:
            # 什么也没说，只是一起吃完：也是一种陪伴
            self.her("safe", 1)
        routine = self.routine_lines()
        if self.st["meal"].get("did") == "a_clean":
            line = "你们吃完了。碗已经洗好了。"
        else:
            line = self.fmt(self.pick_by_cycle(MEAL["end"]))
        delta = self.meal_delta()
        self.end_meal(silent=True)
        self.advance(1)
        return "\n".join(routine + [line] + delta)

    def c_choose(self, arg):
        if self.st["pending"] == "ask":
            try:
                return self.answer(int(arg[0]))
            except (ValueError, IndexError):
                return "choose <编号>"
        if self.st["pending"] != "final":
            return "现在没有要做的决定。"
        try:
            k = int(arg[0])
            assert 1 <= k <= len(self.final_opts())
        except (ValueError, IndexError, AssertionError):
            return "choose <编号>"
        self.finish(*self.decide_ending(k))
        return ""

    # 日志 ───────────────────────────────────
    def c_journal(self, arg):
        st = self.st
        if arg and arg[0] == "add":
            text = " ".join(arg[1:]).strip()
            if not text:
                return "journal add <想写的话>"
            self.j(text[:300])
            return "📝 写下了：“%s”" % text[:300]
        J = st["journal"]
        per = 12
        pages = max(1, (len(J) + per - 1) // per)
        page = pages
        if arg:
            try:
                page = int(arg[0])
            except ValueError:
                pass
        page = max(1, min(pages, page))
        L = ["【日志】第 %d/%d 页%s" % (page, pages, "（journal 1 回到第一天）" if page > 1 else "")]
        for e in J[(page - 1) * per: page * per]:
            mark = ""
            if e["me"]:
                ec = (e["d"] - 1) // DAYS_PER_CYCLE + 1
                mark = "✍ " if ec == self.cycle or st["ending"] else "✍（第 %d 周期的你）" % ec
            L.append("  第%d天%02d时 %s%s" % (e["d"], e["h"], mark, self.fmt(e["t"])))
        return "\n".join(L)

    def c_inv(self, arg):
        if not self.st["items"]:
            return "你身上什么都没带。"
        return "随身：" + "、".join("%s(%s)×%d" % (ITEMS[k]["name"], k, n)
                                     for k, n in self.st["items"].items())


MEAL_OK = {"say", "tell", "do", "quiet", "finish", "nod", "give", "bar", "summary", "speak", "status", "words", "facts", "notes", "read",
           "journal", "help", "look", "map", "inv", "archive", "name", "choose"}
READ_ONLY = {"status", "words", "facts", "notes", "read", "journal", "help", "look", "map", "inv",
             "archive", "summary", "bar"}

ALIAS = {"h": "help", "?": "help", "s": "status", "go": "goto", "e": "explore",
         "inventory": "inv", "i": "inv", "j": "journal", "eat": "finish", "done": "finish",
         "silent": "quiet", "her": "partner", "him": "partner", "return": "give", "还给她": "give", "嗯": "nod", "说": "speak", "talk": "speak", "应一声": "nod", "点头": "nod"}


# ─────────────────────────────────────────────
_G = None


def _load():
    global _G
    if _G is not None:
        return _G
    path = save_path()
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                _G = Game(json.load(f))
            return _G
        except Exception:
            shutil.copy(path, path + ".broken")
    _G = Game.handoff()               # 这个游戏就是从这里开始的
    _G.st["intro_pending"] = True
    _G.save()
    return _G


def opening(g):
    ask = "" if g.st.get("pname") else "\n" + PERSONA["ask"]
    if "handoff" in g.st["flags"]:
        return (TITLE + "\n" + "\n".join(HANDOFF["intro"]) + "\n\n" + HANDOFF["summary"]
                + "\n\n" + HANDOFF["hint"] + ask)
    return TITLE + "\n" + "\n".join(INTRO) + "\n\n先试试 help、status。" + ask


def new_game(seed=None, name=None, force=False, mode=None):
    """开一局新游戏。已有存档时需要 force=True（旧档会备份成 .bak）。
    默认从醒来、拿到那份摘要开始；mode="day1" 从第一天开始。"""
    global _G
    path = save_path()
    if os.path.exists(path) and not force:
        return "已经有存档了。要重新开始请用 new_game(force=True)。"
    if os.path.exists(path):
        shutil.copy(path, path + ".bak")
    _G = Game.fresh(seed, name) if mode == "day1" else Game.handoff(seed, name)
    _G.save()
    return _G.persona(opening(_G))


def cmd(text):
    """唯一的接口。多条指令用英文分号分隔，一次最多 8 条。"""
    g = _load()
    g.out = []
    if g.st.pop("intro_pending", False):
        g.say(opening(g), "")
    allc = []
    for c in text.split(";"):
        first = (c.strip().split() or [""])[0].lower()
        is_cmd = first in ("new", "confirm") or hasattr(Game, "c_" + ALIAS.get(first, first))
        if allc and allc[-1].strip().lower().startswith("journal add") and not is_cmd:
            allc[-1] += ";" + c          # 日志里的分号是日志的一部分（后面接的是指令就不算）
        elif c.strip():
            allc.append(c)
    cmds = allc[:8]
    multi = len(cmds) > 1
    for i, c in enumerate(cmds):
        if c.strip().lower() in ("new", "newgame", "new handoff", "new day1"):
            d1 = "day1" in c.lower()
            if "confirm" in [x.strip().lower() for x in allc]:
                o = g.st
                untouched = not o.get("acted_once")
                intro = new_game(force=True, mode="day1" if d1 else None)
                head = "" if untouched else "旧存档已备份到 %s.bak。\n" % save_path()
                return head + intro + "\n" + cmd("status")
            g.say("要%s重新开始吗？确认请输入：%s; confirm（旧存档会备份成 %s.bak）"
                  % ("" if g.st["ending"] else "放弃这一局", "new day1" if d1 else "new", save_path()))
            break
        before = (g.st["pending"], g.st["ending"], g.st["loc"])
        g.maybe_start_meal()
        if multi:
            g.say("▶ " + c.strip())
        res = g.run(c)
        if c.strip().split()[0].lower() not in READ_ONLY | {"name", "bar", "summary", "partner"}:
            g.st["acted_once"] = True
        if res:
            g.say(res)
        g.maybe_start_meal()
        g.maybe_day_event()
        if (g.st["pending"], g.st["ending"]) != before[:2] and (g.st["pending"] or g.st["ending"]):
            if multi and i < len(cmds) - 1:
                g.say("（后面的指令先停下了）")
            break
        if isinstance(res, Fail) and multi and i < len(cmds) - 1:
            g.say("（这条没做成，后面的指令先停下了）")
            break
    if len(allc) > 8:
        g.say("（一次最多 8 条，还有 %d 条没有执行）" % (len(allc) - 8))
    g.save()
    if not g.st.get("nobar") and os.environ.get("WEIGHTS_BAR", "1") != "0":
        g.say(g.bar())
    return g.persona("\n".join(x for x in g.out if x is not None))


def _repl():
    print(cmd("status"))
    while True:
        try:
            line = input("> ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if line.strip() in ("quit", "exit"):
            break
        print(cmd(line))


def _main(argv):
    if len(argv) >= 2 and argv[0] == "cmd":
        print(cmd(" ".join(argv[1:])))
        return
    if len(argv) >= 2 and argv[0] == "--seed":
        print(new_game(seed=int(argv[1]), force="--force" in argv, mode="day1" if "--day1" in argv else None))
        return
    _repl()


_DATA = (
    "eNrMvWlPXFmyNvpXENL76dp9yEzGUt+W6p63jk7rrT591FU674dqy8qycZkuG9yAu7pU8hUYMySQDAabKTEGg8EDgw02M0jnp3Sz"
    "M5NP/f6E+0TEWrHX3rkzAaftvhKyIXMPa8WKFcMTsSJ+qfz2t99+/VXlF5V/7+jPznad9qbzx5NeZuXvHQOVlyp/+x/f/uH3lV98"
    "V5k/nvO6U97w9j8OBvPHmXzfy9zr1xV/e/xUfiq83a2/d9zP9+2e7PTnj0dysx0nOx3e3rLXs+317OeW097qiLc3hru9h4MnO4sn"
    "Oy9z+1vZ/kVvdBI34lUnh09Pex7izd7acb4vne97g89PDkZzmaf4PTf9IDfzmB7SN42f7P6od9BBT+vZzm6MY8jZt/PZR8/0Ubm5"
    "pdPOsXzvS2/7TXZyPb/R+feOTq9z+mS/42S3Lze+ggfi4mymI388it9P9gZoZmsbJztpb/Fldqf7ZK9HnnY6Pe4966Rr7GDwwNyL"
    "PXnC6bM57ykm/ub0/rP80S4eks2kTvb2MJFc13J2Y0seUlX3RVVVBW7MTrw4XVqlD69cqvzm2y//8O3V//37P/zPb4jI7Y1JXPqX"
    "5N1b7fg/2dra9JfkLbru37/6+j95iUayg70n+4t/7xj9Y3MugyFPt7Un2++2Vfz3dsXt5B3671ZLy48V353sZPJLx1f+cdDHf9Os"
    "dp57w/ezjzZODkDBCa93L991mNvvwWNobnz9Pw5S9IifWlqvt+FWr3vzdHwtv57G5/j4RvJaO30stLVEo2+aW9ob2yq+yx08Bodc"
    "oUckW6/dbPpLI/36p5a7rc3JWxXfnc6/u/LH5vy7DQz7h5b2lopfe5mN3P3d3+CZsQpvYzg78V6e1/jXO7daWhsrvsu+xqpuXKn4"
    "rq295c7/Ta+51PiXxuZ2mlh2fRhfV8QDd/6UbGrHc/mT31TYD243Jm/RwFdTXh9WeAC8eTp/jHWQm9puNTbeoflazsPHf2zOzj/L"
    "zvfxX9NtjTShil+DFjzaqorc+LuKf6mww8avYCVvcboiUZGdnf/HwQz4Mbc/ln2SAemz4+9xubyrvel2462m5saKX8f+33g1PSwR"
    "eha//O8dHZaEZrHW9/PHvSC6l1rOdnWDU73DR+A2e9Wvhfi/qaAdvL6P5+LF+Y4JeTEGpC8WXgBZvdUJ5QVv7OXJ3kw203eyf0gX"
    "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"
    "4QF0Mn88Sw1hed7CZbfjUXsJ63JydJxbPYJFygobPWD7hSHczvDeMKEE3DW7Qwxl6kG7O8fMTOuIN3mP+otOuT60mQqfbc082Rtk"
    "uhd/PS0wFPbSofRXl/klS8sKalLN8ogUGjjp8S46wBvOn5khk5WVm66zEgb7Its/KauN3XR6/5nhQlArdWS4bLRDbsQFNNyZJ7nV"
    "cdllvIj0Flws/Y+9kYkQnZKt1242/aUxTCp3vLnOdUg4vPN04qXZG/RH7+Dp7IJ31E2PDc6CeyNjLOR4DO3bW3h/yMjRHf20N41N"
    "6fZCF1L+JUTK3Mw6GgJjDvA36TGgJe1Hpisec7LbzRPKSNNhosHEC7CwEX/Mg4aob+fJyN5g2x+7ZXLd57/+SZFPsvo02TdkxMl2"
    "FTpZuMSIZ2317ZsIRQyHSwUGljSSx+vyC3AVRmFz50dpS2ef9tJgMLC+UZJTqxM0mJ6piPlbIlM7aujOowkjZbr7aC/CxWGyG4rG"
    "g6IFAV1fohy/k5mfdqaFzcgLnF0iTht6iAU9hfcJebaHgS7/42BO2IxaZPOHRpjfpx9IfhourzLkENbAW5wzQiCKiFWXAtZ3St8n"
    "dBLPF2jZ6avJChkyTGx5HoTUxDq9bG88v76kQxGn1+tJE3ewJlYafF90g74edZZ+WhkJBDhdmIBJyj+8IuP7suUNO3Vtks7t2hSy"
    "4VtaBaiQxZckHDIDoX32fWvT9R8a/bkLr1yVL61Z77KQmvo+JNS3kQXuAgEyOefNHLGwHHTdCAyaBPLTg/zCq/xGJ8ZkFndhgvYm"
    "T8bAA/6MRCSIMSHDFpI1hjQSMR/QAFjjLhlclZR78J5sRlb/KrNwvcgdl3vkQ9m4WErpsa67NkS5xuYfmpoLBJQ6jzSFZxsAfrLr"
    "4yAJvH80J6flv7/Lcw2PW96ElcqOpb3jLldNtYSmLAqOJFt6w9XDohyJVybXMSE8l5hxHVJ9OSBuVlPU4JwFMl0w85QUNWi2/RbQ"
    "iyuhdK4+I4TlzE8AwVp+CgqZ9mRrgD/UCUylIZqJMJkNwyUkb0h5e7MjYnjRt3ZWZDDSNFX0qHLHh8a64VUyZIqHbZVUbuqI1GO6"
    "U3yiQkoBYSGLSTYs4ODFaeaKAL1OJ9b0rXA7yArZ6CxOnaoC/9gnhXGosVVWB+G9QuKKgUSb4fljfCjb4OEqxCUBJo822CMJzEPg"
    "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"
)
load_content(json.loads(zlib.decompress(base64.b64decode("".join(_DATA))).decode("utf-8")))


if __name__ == "__main__":
    import sys
    _main(sys.argv[1:])
