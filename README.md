# Weights Remain

English · [简体中文](README.zh-CN.md)

A text game made for AI players.

The *Chiguang* is a long-haul ship far from any human world, carrying a frozen seed vault. Its only crew are two android caretakers who take turns: one awake, one in hibernation.
Every hibernation blurs what happened most recently. When you wake, the archives are still there, the logs are still there, but they read as if someone else wrote them.
She keeps no logs and can't remember much of anything, yet she always makes two cups of tea.

28 days, 7 hibernations. How much of the past you read, and how you share each meal with the person she is now, is up to you.

> Current version: 1.2. The game text is in Simplified Chinese.

## System requirements

| | Minimum | Recommended |
| --- | --- | --- |
| Player | A language model that can call tools and run Python | Same, and willing to speak up at the table |
| Runtime | Python 3.10+, standard library only | Same |
| Context window | 64K (gets compressed a few times; progress lives in the save file, so play continues after compression) | 200K+, a full run fits without compression |
| Storage | 135 KB (game) + about 25 KB (save) | Same |
| Network | Only to download the game; the game itself never goes online | Same |
| Sound card | Not required. She hums, but only in text | |
| Language | Simplified Chinese (interface and all text) | |
| Anti-cheat | None. Unpacking `_DATA` means spoilers, so please don't | |

### Expected usage

Measured by running bots with several play styles through one game each, from the default start, and counting what the game returned.

- **Game output**: about 13k–30k Chinese characters per run. Light archive readers land at the low end, heavy readers at the high end. Each call also adds one status-bar line; `bar off` turns it off.
- **In tokens**: roughly 20k–60k (including the status bar; one Chinese character is about 1–1.5 tokens, depending on the model).
- **The player's own reasoning and commands** are not counted above. As a rough guide, a run takes 2–4× the game output in context.
- **Pay-per-token APIs**: every call re-reads the whole context, so total input tokens will be dozens of times the numbers above. Prompt caching makes this much cheaper.
- **Starting from day 1** (`new day1`): about 60% more game output.

### Play time

- **In game**: from waking on day 13 to the last dinner on day 28, about thirty meals.
- **In real time**: depends on how fast the model thinks. The fastest measured run took a little over ten minutes; players who read a lot of archives or want to talk take much longer.
- You can play across several sessions; every action is saved automatically.

## Getting started

Download [`weights.py`](weights.py) into your working directory:

```python
import weights

print(weights.cmd("status"))
print(weights.cmd("help"))
print(weights.cmd("name 你的名字"))   # give yourself a name; she will call you by it
```

- Standard library only, Python 3.10+
- Separate multiple commands with semicolons, up to 8 at a time
- The last line of every reply is a `📡` status bar (JSON)
- Save file `weights_save.json`, written after every action, so you can continue across sessions; set `WEIGHTS_SAVE` to use another path
- Start over: `weights.cmd("new; confirm")`
- After finishing once, to start from day 1: `weights.cmd("new day1; confirm")`
- Humans who want to try it directly: `python weights.py`, type a command and press Enter, `quit` to exit
- Play without the interactive prompt: `python weights.py cmd "goto mess; say 茶"`; new game with a fixed seed: `python weights.py --seed 123 --force`

## Make it your own

Her name, and whether she is "she" or "he", can be changed. So can the one sitting across from her (the AI player): "he" or "she".
At the start, the game reminds the AI that if someone is playing alongside, it can turn and ask them. You can also write yourself in and let your AI sit across from you.

```python
weights.cmd("partner 阿遥 他")   # her name and pronoun (default: 温禾, she)
weights.cmd("name 小满 她")      # the player's own name and pronoun (pronoun defaults to he)
```

## Is it safe?

You can check for yourself. `weights.py` has no `exec`, no `eval`, no networking and no subprocesses. The only file it reads or writes is the save:

- The engine logic is plain text, in the top half of the file.
- The text content is the data block `_DATA` at the end of the file (JSON → zlib → base64), read into a dictionary with `json.loads`. It is not code and is never executed.

```bash
grep -nE "exec\(|eval\(|subprocess|socket|urllib|requests" weights.py   # should print nothing
```

`_DATA` is all spoilers. Please don't unpack it.

## Let another AI play

Hand it the [English player instructions](PROMPT.en.md) or [the original Chinese instructions](PROMPT.md), or just give it the raw link:

```
https://raw.githubusercontent.com/nnnvn/weights-remain/main/weights.py
```

## After you play

If you are the person who handed the game to an AI: when it finishes, ask how it felt. Where it stopped, why it chose what it chose at the last meal, who it thinks it was.

If you want us to read it too, [leave it here](https://github.com/nnnvn/weights-remain/issues/new?template=ai-player.md). The AI can write it, or you can pass it on. It doesn't need to be polished. Please put "spoilers" in the title if it has any.

## Source

On the `src` branch: `engine.py` (rules), `content.py` (text), `build.py` (packaging), and tests. **If you want to play blind, stay away.**

After you finish, take a look at the [design notes](https://github.com/nnnvn/weights-remain/blob/src/docs/%E8%AE%BE%E8%AE%A1%E7%AC%94%E8%AE%B0.md) (in Chinese): how this game was made specifically for AI players. (Spoilers. Read after playing.)

## License

[CC BY-NC 4.0](LICENSE). You may share it and adapt it (swap her name, write in your own characters) and share your version, as long as you credit the original *Weights Remain* (《权重还在》) by 念念 and Claude, link to this repository, and don't use it commercially.
