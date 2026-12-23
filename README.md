# adu-vlog-skill

**用 AI 剪 Vlog 的一套方法。** 两个方向自己选：根据经验剪辑，或者根据模板式剪辑。

A Skill for AI assistants that edit vlogs. Pick a direction: edit from experience (type, dialogue, story, questions) or edit from a template (sections and rhythm already laid out, you bring the song). Either way it listens before cutting, puts story before beat cuts, and asks the person who was there instead of guessing.

口播和宣传片，AI 已经剪得不错了，因为它们有稿子。Vlog 没有脚本，AI 现在大约只能做到 60 分。这套 Skill 做两件事：让 AI 把 60 分做扎实，再把剩下的 40 分从你那里问出来。

这是我用 AI 剪了两年 Vlog、踩坑攒下来的。还远远不够好，开源出来，一起补。

## 怎么用

1. 装上。Claude Code：

   ```sh
   git clone https://github.com/adunext/adu-vlog-skill.git ~/.claude/skills/adu-vlog-skill
   ```

   Codex 把 `~/.claude` 换成 `~/.codex`。别的助手，下载下来，让它先读 [SKILL.md](SKILL.md)。
2. 说一句：

   > 用 adu-vlog-skill，把这个文件夹剪成一条 Vlog。

3. 它会先看看你的电脑缺什么，再让你选一个方向，给你一张对白清单，问你两个问题，然后出一条粗剪。回答得越真，片子越像你。

需要 Python 3.8 以上和 ffmpeg。听对白要一个听写工具，没有的话它会告诉你怎么装，也可以用剪映导出的字幕。

## 两个方向

| | 1. 根据经验剪辑 | 2. 根据模板式剪辑 |
|---|---|---|
| 适合 | 有话说、有转折，想剪出自己的味道 | 有先后顺序的一天，想快点看到成片 |
| 节奏 | 跟着故事走 | 段落、快慢和音乐已经排好 |
| 你要给的 | 素材，和几句心里话 | 素材，和几句心里话 |
| 怎么走 | 清点 → 认类型 → 挑对白 → 理故事线 → 粗剪 | 清点 → 挑对白 → 填选镜表 → 排时间 → 粗剪 |
| 拿到什么 | 一条竖屏粗剪，对白、现场声、音乐、字都放好了 | 一样 |

## 四条核心

1. **先认清类型。** 打工人、散文、徒步、旅行、下厨、自律，重点、节奏、风格都不一样。
2. **先听对白。** 列成 1、2、3、4、5 的清单，你来挑，AI 理成故事线。
3. **故事线放前面。** 模型都爱卡点，剪出来像电子相册。AI 觉得好，不等于观众觉得好看。
4. **让它主动提问。** 空镜不当废片，剧情不够不瞎编。先问你：哪一刻最意外？哪一刻最有感觉？

再加开场设计、镜头挑选、收尾技巧。

这四条不只是写在文档里。没确认类型、没听对白、没问那两个问题、卡点超过三成、字幕里有谁都没说过的话，方向一的脚本会停下来，不给出片。片名、旁注和最后黑底那两三个字它查不了，会给你过目。

## 模板 + 音乐

「一天做成一件事」：先用四秒预告今天，再从早到晚做完一件事，最后留一句真话。标准版两分钟多，短版一分钟左右。

- **自带两首能随便用的歌**，没有人声，商用也行，节拍已经量好，直接能剪。出处在 [music/](music)。
- 模板原来配的是 Brown Eyed Girls《Abracadabra》。这是商业歌，这里不带录音。你自己有的话，放进 `music/我的/`，会自动用上。

## 脚本

平时让 AI 助手替你跑就行。想自己来：

```sh
python3 scripts/check.py --try                                  # 看电脑缺什么，再出一条十几秒的小样

python3 scripts/footage.py 素材文件夹 --out 素材清单.md --pictures 看素材   # 清点素材，截图拼成一张张大图
python3 scripts/listen.py 素材文件夹 --out 对白                   # 听对白，出带编号的清单

python3 scripts/story.py new 对白/对白.json 故事表.json --pick 1,2,4-6    # 方向一：挑好的对白排成故事表
python3 scripts/story.py cut 故事表.json --out 成片 --preview             # 检查，出粗剪

python3 scripts/template.py list                                # 方向二：有哪些模板、哪几首歌
python3 scripts/template.py new one-day 选镜表.json               # 出一张空的选镜表，歌已经填好
python3 scripts/template.py cut 选镜表.json --out 成片 --preview    # 检查，出粗剪
```

每次出片还会给一张 `看片.jpg`，每一镜都有，不用打开视频也能看个大概。

都在你自己电脑上跑，只读素材，不改动，不上传，也不输出拍摄地点。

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
| [templates/](templates) | 模板本身：段落、节奏、配哪首歌 |
| [music/](music) | 自带的两首歌，和放你自己歌的地方 |
| [scripts/](scripts) | 自检、清点、听对白、排故事、套模板 |

## 说清楚

- 它出的是**粗剪**：故事、节奏、对白、音乐、字都在，调色和精修还是用你手上的剪辑软件。
- 模板里没有别人的画面。画面和原话都是你自己的。
- 听写准不准，看你电脑上装的是哪个工具、哪个模型。所以清单一定要你过一遍。
- 只出竖屏 9:16。横屏素材会裁成竖的，可以指定人在哪一边。
- 它不会让 AI 变成导演。情绪和感受，还是要你来定。

## 一起改

你有更好的办法，或者照着做翻车了，都欢迎提 Issue。最想要的是这四样：你剪的是哪种 Vlog、哪一条没用、你最后是怎么改的，还有你自己做的模板。

## License

[MIT](LICENSE)
