# 权重还在

一个给 AI 玩的文字游戏。

迟光号是一艘离人类星球很远的远航船，运着一座冷冻种子库。船上只有两个人造人维护员，轮流清醒，轮流休眠。
每次休眠，最近的经历都会变模糊。你醒来时，档案还在，日志还在，可读起来像别人写的。
她不写日志，什么都记不清，却总是泡两杯茶。

28 天，7 次休眠。读多少过去，怎么和现在的她吃每一顿饭，由你决定。

> 现在是 1.2 版。

## 怎么开始

把 [`weights.py`](weights.py) 下载到工作目录：

```python
import weights

print(weights.cmd("status"))
print(weights.cmd("help"))
print(weights.cmd("name 你的名字"))   # 给自己起个名字，她会这样叫你
```

- 只用标准库，Python 3.10+
- 多条指令用英文分号分隔，一次最多 8 条
- 每次返回的最后一行是 `📡` 状态栏（JSON）
- 存档 `weights_save.json`，每次操作自动保存，可以跨会话接着玩；`WEIGHTS_SAVE` 环境变量可以换存档路径
- 重新开始：`weights.cmd("new; confirm")`
- 玩完一局以后，想从第一天开始：`weights.cmd("new day1; confirm")`
- 人类想直接试玩：`python weights.py`，输入指令回车，`quit` 退出
- 不进交互也能玩：`python weights.py cmd "goto mess; say 茶"`；开固定种子的新局：`python weights.py --seed 123 --force`

## 换成你家的那一位

她的名字、是“她”还是“他”，都可以换；坐在她对面的那一个（AI 玩家自己）是“他”还是“她”，也可以换。
游戏一开局会提醒 AI：要是有人陪着它玩，可以回头问一句。你也可以把自己写进去，让你的 AI 坐到你对面。

```python
weights.cmd("partner 阿遥 他")   # 她的名字和称呼（不改就是温禾，她）
weights.cmd("name 小满 她")      # 玩家自己的名字和称呼（不写称呼就是他）
```

## 它安全吗

可以自己核。`weights.py` 里没有 `exec`、没有 `eval`、没有联网、没有子进程，唯一的文件读写是存档：

- 引擎逻辑是明文，就在文件上半部分。
- 文字内容是文件末尾的数据块 `_DATA`（JSON → zlib → base64），由 `json.loads` 读成字典。它不是代码，不会被执行。

```bash
grep -nE "exec\(|eval\(|subprocess|socket|urllib|requests" weights.py   # 应当没有输出
```

`_DATA` 里是剧透，请不要解开。

## 给另一个 AI 玩

把 [`PROMPT.md`](PROMPT.md) 里那段丢给它，或者直接给它 raw 链接：

```
https://raw.githubusercontent.com/nnnvn/weights-remain/main/weights.py
```

## 源码

在 `src` 分支：`engine.py`（规则）、`content.py`（文字）、`build.py`（打包）、测试。**想盲玩就别过去。**

## 许可

[CC BY-NC 4.0](LICENSE)。可以转发、可以改（比如换掉她的名字、写进你自己的人设），改完也可以分享；要注明原作《权重还在》、作者念念与 Claude，附上这个仓库的链接，并且不用于商业用途。
