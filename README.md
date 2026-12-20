# kıymık

**Turn a long video into vertical Shorts, on your own computer.** One command finds the lively moments, cuts them at pauses, makes them 9:16 and adds word-by-word captions.

[Türkçe](README.tr.md)

![A wide rocket launch video on the left, with the chosen moment marked on its loudness chart. On the right, the vertical clip kıymık made from it, with captions.](docs/demo.gif)

- **Free and private.** No account, no API key, no watermark. Your video is never uploaded.
- **Small.** One Python file with no required packages, plus ffmpeg.
- **Ready to post.** 1080×1920, 30 fps, sound levelled for YouTube Shorts, Reels and TikTok.

*Kıymık* is Turkish for "splinter": a small sharp piece of something bigger.

## Install

You need [Python 3.9+](https://www.python.org/downloads/) and [ffmpeg](https://ffmpeg.org/download.html).

```bash
pip install "kiymik[captions] @ git+https://github.com/Lupinwesterveld/kiymik"
```

Leave out `[captions]` if you don't want automatic captions. The first captioned run downloads a speech model; after that it works offline.

## Use

```bash
kiymik podcast.mp4
```

You get three clips of about 30 seconds in the `shorts` folder.

| I want to... | Command |
|---|---|
| Make 5 clips of about 45 seconds | `kiymik talk.mp4 -n 5 -l 45` |
| See the chosen moments first | `kiymik talk.mp4 --plan` |
| Cut a part I picked | `kiymik talk.mp4 --start 1:23 --end 1:50` |
| Fill the whole screen | `kiymik talk.mp4 --layout crop --focus 0.3` |
| Add music that ducks under speech | `kiymik talk.mp4 --music song.mp3` |
| Use my own subtitles | `kiymik talk.mp4 --srt talk.srt` |
| Change the highlight colour | `kiymik talk.mp4 --color "#4ADE80"` |

`kiymik --help` lists everything.

## How it picks moments

It measures loudness every half second and finds the scene changes. A part scores higher when it is loud for that video, changes a lot, starts strong, and has cuts. Long silences lower the score. Each edge then moves to a nearby pause if there is one.

It does not understand what is being said. A quiet but brilliant sentence will be missed, so check with `--plan` and use `--start` and `--end` when you know better.

`--layout crop` keeps a fixed part of the picture; it does not follow faces.

## Contributing

Issues and pull requests are welcome in English or Turkish. Run the tests with:

```bash
python -m unittest discover -s tests
```

## License

[MIT](LICENSE). Made by Ribrat Game Studio.
