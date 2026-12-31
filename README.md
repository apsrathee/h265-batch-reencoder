# h265er

Makes your videos smaller with H.265, and **never deletes an original**. For Linux, with a window and a terminal command.

![h265er comparing an original with its smaller copy](docs/window.png)

> **Used the old `h265_batch.sh`?** Delete it. It removed each original after checking only the codec and length of the new file, and a file can pass both and still be unwatchable. This is a complete rework.

## The promise

1. **It never deletes an original.** Swapping only moves it to `_h265 old`. Deleting that folder is up to you.
2. **Every frame is compared with the original.** Any mismatch is a failure.
3. **It tests first**, on your own videos, and shows the time and size to expect.
4. **It stops after two failures in a row.** That means the encoder or drive has a problem, not the video.

## Install

```bash
sudo dnf install python3-pyside6 smartmontools
git clone https://github.com/apsrathee/h265-batch-reencoder.git ~/h265er
~/h265er/install.sh
```

That adds **h265er** to the menu and the terminal. `install.sh --remove` takes both away again.

You need Python 3.10 or newer, and ffmpeg 5.1 or newer with `libx265` and, for the GPU, `hevc_vaapi`.

**Optional, one time:** let it read the drive's temperature, so it can pause a hot drive and refuse a failing one.

```bash
echo "$USER ALL=(ALL) NOPASSWD: /usr/sbin/smartctl" | sudo tee /etc/sudoers.d/smartctl-nopasswd
sudo chmod 440 /etc/sudoers.d/smartctl-nopasswd
```

## Use it

1. **Convert.** Drop a folder, press **Test**, pick GPU or CPU, press **Convert**. New files go into `_h265 new`.
2. **Review.** Drag the line to compare original and new. Play a few. Tick the ones you like.
3. **Swap.** Hold the button. New files take the originals' place, and originals move to `_h265 old`. **Undo** reverses it.
4. When you're sure, delete `_h265 old` yourself. Only then is the space free.

**Check** looks for damaged videos in any folder and changes nothing.

| Word | Meaning |
|---|---|
| Waiting | Will be converted |
| Good | Converted, and every frame matches |
| Swapped | The new file is in place |
| Failed | Didn't match. The new file was thrown away |
| Skipped | Left alone, with the reason next to it |

Shortcuts: `Ctrl+1` `Ctrl+2` `Ctrl+3` pages, `Ctrl+O` open, `Ctrl+F` find, `F5` look again. In Review, `Space` ticks and `Enter` plays. It follows your system's light or dark mode and its animation setting. `H265ER_THEME=light` or `dark` overrides the mode.

### Terminal

```bash
h265er convert FOLDER          # test, show the estimate, ask, convert
h265er list    FOLDER
h265er swap    FOLDER
h265er undo    FOLDER
h265er check   FOLDER
```

Options: `--cpu`, `--time MIN`, `--retry`, `--yes`, `--drive /dev/sdX`. See `h265er --help`.

## How a file is checked

| Check | What it catches |
|---|---|
| Written to disk, then read back from the disk and not from memory | Bad writes |
| No errors while decoding all video and sound | Broken streams |
| Same number of frames, each shown at the same time | Cut-off files, wrong speed |
| Each frame averaged to 96x54 tiles, every tile compared with the original | Smears, blocks, wrong colours, dark scenes turned black, even in a small area |
| Overall similarity (SSIM) of each frame | Garbage pictures |
| Old sound minus new sound, second by second | Garbled, missing or out-of-sync sound |
| Aspect ratio and colour information | Files that would play stretched or in the wrong colours |
| Checksum, tested again just before replacing | Anything that changed after the check |

In a test with one random damaged spot per file, this caught 80 of 80 files. Only decoding the file, with no comparison, caught 13 of 80. That is also why **Check** can miss small damage in files that have no original to compare with.

Before each batch the check is tested too: a wrong patch and a wrong tone are planted in a sample, and nothing is converted unless both are noticed. That guards against an ffmpeg update that quietly makes the comparison blind.

Checking reads both files and takes time. The estimate includes it.

## What it skips

10-bit and HDR, AV1 and VP9, interlaced video, files with subtitles or several video tracks, links to files elsewhere, two videos that would get the same name, and files that would shrink by less than 5%.

If something can't be carried over, such as a phone's location or a sensor track, that is written next to the file so you can decide before swapping.

## Limits

- **You need free space** for the new copies until you delete the originals. For a big library, work in rounds.
- **This isn't a backup.** If the drive dies, both copies go. Keep a second copy elsewhere, and don't clear a memory card before you have one.
- **The check is tuned for quality 18.** From about 28 upwards, grainy or fast scenes lose enough detail to be rejected.
- **Camera names repeat.** A new video with the name of one you already swapped is left alone until you rename it.
- If power fails, the file in progress starts over, and a half-done swap is put back.

## GPU or CPU

You choose between two encoders. In the terminal, add `--cpu` for the second one.

| Encoder | What it uses | Speed | Compression efficiency |
|---|---|---|---|
| `hevc_vaapi` (default) | GPU hardware encode via Mesa's `radeonsi` VA-API driver | Fast — 15-20x+ real-time on a Polaris-class card | Lower — see below |
| `libx265` | CPU software encode | Slow — sub-1x real-time on a 4-core CPU | Higher — full psycho-visual RDO |

Before a batch, the chosen encoder converts and checks short pieces of your own footage. If that fails, nothing is converted. It never switches encoder by itself.

**Treat the GPU encoder as unproven.** On 30 Dec 2026 it produced 36 broken files out of 36 on an RX 570, without reporting a single error. Similar reports exist for the RX 580 ([garbled HEVC output](https://bugs.freedesktop.org/show_bug.cgi?id=109538)). The exact cause of the 30 December failure isn't known.

### Why not AMF?

An earlier version of this script targeted AMD's `hevc_amf` encoder instead. That turned out to be a dead end, not a config problem:

- AMD **discontinued AMF on Linux as of driver release 25.20** — their own release notes state "AMF will no longer be included in the release... AMF users are advised to transition to VA-API / Mesa Multimedia."
- Even the community's unofficial AMF successor package only supports **RDNA3-and-later** GPUs. Anything Polaris/Vega/RDNA1/RDNA2 (e.g. the RX 570 this script was built against) has no viable AMF path at all — attempting it fails with `DLL libamfrt64.so.1 failed to open`, because that proprietary runtime library simply isn't shipped for these cards anymore.
- VA-API, by contrast, is fully open-source, ships as part of Mesa, and — critically — **already includes real hardware HEVC encode support** for these older cards. Confirm yours does before relying on this script's default:
  ```bash
  vainfo 2>&1 | grep -i hevc
  ```
  You want to see `VAProfileHEVCMain : VAEntrypointEncSlice` (encode, not just `VAEntrypointVLD` which is decode-only).

### The compression-ratio tradeoff

This is the part that's easy to miss: **VAAPI's `-qp N` and x265's `-crf N` are not the same number scale, even though they look similar.**

`libx265`'s CRF is a full perceptual-quality-targeting mode — adaptive quantization across each frame (`cu-tree`), psycho-visual rate-distortion weighting (`psy-rd`), and a 20-frame lookahead deciding where bits actually matter. It spends very few bits on regions that don't need them and more on regions that do, frame by frame.

`hevc_vaapi`'s `-qp N` (Constant QP) is a much blunter instrument — it applies the same fixed quantization step everywhere, with no adaptive weighting and a simpler hardware mode-decision/motion-search than x265's software RDO. It can't tell "static background, safe to compress harder" from "moving detail, needs the bits" — so it spends more bits everywhere, uniformly, just to hit the same nominal quality number.

Measured on identical source footage (Canon 600D MOV, same file, same nominal "18"):

| | `libx265 -crf 18` | `hevc_vaapi -qp 18` |
|---|---|---|
| Output bitrate | ~10.9 Mbps | ~31.1 Mbps (**2.85x higher**) |
| Compression ratio | ~79-80% size reduction | ~40-45% size reduction |
| Encode speed | ~0.35x real-time (CPU-bound) | ~7-20x real-time (GPU-bound) |

**In short: the default VAAPI config trades most of your compression ratio for a ~20x speed gain.** Visual quality at QP18 is not worse — if anything it's more bits than strictly necessary — but the file-size savings that were the whole point of re-encoding will be smaller than a CPU `libx265` pass would achieve.

### Tuning QP for your footage

If compression ratio matters more than encode speed for your use case, raise `QP` until the output bitrate approaches what `libx265 -crf 18` was achieving on comparable content — there's no universal "correct" VAAPI QP-to-CRF mapping, since the gap depends on how static vs. motion-heavy the footage is. A quick way to find your own curve:

```bash
for qp in 22 26 30 34; do
  ffmpeg -y -vaapi_device /dev/dri/renderD128 -i sample.MOV \
    -vf "format=nv12,hwupload" -c:v hevc_vaapi -qp "$qp" \
    -an -t 30 "/tmp/test_qp${qp}.mp4"
  echo "QP=$qp:"; ffprobe -v error -show_entries format=size -of csv=p=0 "/tmp/test_qp${qp}.mp4"
done
```

Watch for the point where size drops sharply without visible quality loss (blockiness in motion, softened detail) — that's usually a good working QP for that content type. Static/talking-head footage tolerates much higher QP than motion-heavy footage before it becomes visible.

Alternatively, VAAPI supports bitrate-targeted modes instead of fixed QP, which can get you closer to a specific file-size target directly:

```bash
ffmpeg -vaapi_device /dev/dri/renderD128 -i in.MOV \
  -vf "format=nv12,hwupload" -c:v hevc_vaapi \
  -rc_mode VBR -b:v 11M -maxrate 14M -bufsize 22M \
  -c:a aac -b:a 192k out.mp4
```
Confirm your driver actually exposes `VBR` mode first: `ffmpeg -h encoder=hevc_vaapi 2>&1 | grep -A5 rc_mode`.

## Settings

At the top of `app/core.py`, in `Settings`: `qp` (GPU quality, 18), `crf` (CPU quality, 18), `preset`, `temp_halt` and `temp_resume` (58 and 53 °C). `VAAPI_DEVICE` picks another GPU.

## How it's built

| File | Job |
|---|---|
| `app/core.py` | Everything that touches files. Standard library only |
| `app/window.py` | Connects the engine to the window |
| `app/ui/` | The window itself, in Qt Quick. Colours, type and motion are in `Theme.qml` |
| `tests/` | `python3 tests/test_core.py` and `python3 tests/test_window.py` |

The tests break files on purpose, cut the power halfway through a swap, and click through the real window. One reads the source code and fails if a delete is added anywhere else.

**Why Python:** 99.7% of a run is spent inside ffmpeg, which is C and assembly. A faster language wouldn't be noticeable.

## License

MIT, see [LICENSE](LICENSE). The typeface is [Archivo](https://github.com/Omnibus-Type/Archivo), under the SIL Open Font License in `app/fonts/OFL.txt`.
