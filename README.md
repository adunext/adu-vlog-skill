# adu-vlog-skill

**用 AI 剪 Vlog 的一套方法。** 两个方向自己选：根据经验剪辑，或者根据模板式剪辑。

A Skill for AI assistants that edit vlogs. Pick a direction: edit from experience (type, dialogue, story, questions) or edit from a template (sections and rhythm already laid out, you bring the song). Either way it listens before cutting, puts story before beat cuts, and asks the person who was there instead of guessing.

口播和宣传片，AI 已经剪得不错了，因为它们有稿子。Vlog 没有脚本，AI 现在大约只能做到 60 分。这套 Skill 做两件事：让 AI 把 60 分做扎实，再把剩下的 40 分从你那里问出来。

这是我用 AI 剪了两年 Vlog、踩坑攒下来的。还远远不够好，开源出来，一起补。

## 怎么用

1. 下载本仓库，把整个文件夹放进你的 AI 助手的 skills 目录。Claude Code 是 `~/.claude/skills/adu-vlog-skill/`，Codex 是 `~/.codex/skills/adu-vlog-skill/`。别的助手，让它先读 [SKILL.md](SKILL.md) 就行。
2. 说一句：

   > 用 adu-vlog-skill，把这个文件夹剪成一条 Vlog。

3. 它会先让你选一个方向，再给你一张对白清单，再问你两个问题。回答得越真，片子越像你。

## 两个方向

| | 1. 根据经验剪辑 | 2. 根据模板式剪辑 |
|---|---|---|
| 适合 | 有话说、有转折，想剪出自己的味道 | 有先后顺序的一天，想快点看到成片 |
| 节奏 | 跟着故事走 | 段落和快慢已经排好 |
| 你要给的 | 素材，和几句心里话 | 素材，几句心里话，一首歌 |
| 怎么走 | 清点 → 认类型 → 挑对白 → 理故事线 → 剪 | 清点 → 挑对白 → 量歌 → 填选镜表 → 排时间 → 粗剪 |

## 四条核心

1. **先认清类型。** 打工人、散文、徒步、旅行、下厨、自律，重点、节奏、风格都不一样。
2. **先听对白。** 列成 1、2、3、4、5 的清单，你来挑，AI 理成故事线。
3. **故事线放前面。** 模型都爱卡点，剪出来像电子相册。AI 觉得好，不等于观众觉得好看。
4. **让它主动提问。** 空镜不当废片，剧情不够不瞎编。先问你：哪一刻最意外？哪一刻最有感觉？

再加开场设计、镜头挑选、收尾技巧。

## 自带的两个小脚本

需要 Python 3.8+ 和 ffmpeg，不用装别的。只在你的电脑上读文件，不改动，不上传，也不输出拍摄地点。

清点素材：

```sh
python3 scripts/footage.py 你的素材文件夹 --out 素材清单.md
```

用模板：

```sh
python3 scripts/template.py list                               # 有哪些模板
python3 scripts/template.py beat 歌.mp3                         # 量节拍
python3 scripts/template.py new one-day 选镜表.json              # 出一张空的选镜表
python3 scripts/template.py plan 选镜表.json --out 成片           # 检查，排时间，出时间表和字幕
python3 scripts/template.py cut 选镜表.json --out 成片            # 出一条竖屏粗剪
```

选镜表可以让 AI 助手替你填，你只管看时间表。

## 里面有什么

| 文件 | 讲什么 |
|---|---|
| [SKILL.md](SKILL.md) | 选方向、总流程、交片前检查 |
| [types.md](references/types.md) | 先认清类型 |
| [dialogue.md](references/dialogue.md) | 先听对白 |
| [story.md](references/story.md) | 故事线放前面 |
| [interview.md](references/interview.md) | 主动提问 |
| [opening.md](references/opening.md) | 开场设计，四秒预告 |
| [shots.md](references/shots.md) | 镜头挑选，哪些快、哪些要等 |
| [ending.md](references/ending.md) | 收尾技巧 |
| [editing.md](references/editing.md) | 声音、字幕、排版 |
| [template.md](references/template.md) | 模板怎么用、怎么加一个自己的 |
| [templates/](templates) | 模板本身，只有段落和节奏 |

## 说清楚

- 它是一套方法，加两个小脚本，不是剪辑软件。模板方向能直接出一条没有字的粗剪；精修还是用你手上的工具。
- 模板里**没有画面，也没有歌的录音**。「一天做成一件事」是按 Brown Eyed Girls《Abracadabra》的节奏排的，想要一样的感觉就自己找来这首；用别的歌也行。发布前确认能用。
- 对白听写要用你自己的听写工具，这里没有带。
- 它不会让 AI 变成导演。情绪和感受，还是要你来定。

## 一起改

你有更好的办法，或者照着做翻车了，都欢迎提 Issue。最想要的是这四样：你剪的是哪种 Vlog、哪一条没用、你最后是怎么改的，还有你自己做的模板。

## License

[MIT](LICENSE)
