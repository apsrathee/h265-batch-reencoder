# Changelog

All notable changes to this script are documented here.

## [6.2] — New look

### Added
- Settings (`Ctrl+,`): light, dark or system appearance, frosted glass on or off,
  animations on or off. All of it is remembered.
- Links to the GitHub page, the changelog and the issue form.
- A back button in the bar. `Alt+Left` and the back button of a mouse work too.
- The name and mark in the bar, and the name on the start screen, drawn by the lines.
- The last three folders on the start screen.

### Changed
- The bar, the next step, menus and dialogs are panes of frosted glass, and the page
  scrolls under them. Lists lie on a sheet of their own colour.
- The lines on the start screen are drawn by the graphics card. The window itself has
  a quarter of the work per frame, and none at all when nothing moves.
- Without a graphics card Qt can use, the panes are solid.
- The window needs Qt 6.7 or newer.

### Fixed
- File names showed cut in half behind the Test button while scrolling.

Converting, checking and rescuing work exactly as in 6.1.

## [6.1] — Rescue

### Added
- A Rescue page and `h265er rescue`: brings back deleted MP4 and MOV videos from
  cards, USB drives and disks (exFAT, FAT, NTFS, or no file list at all).
- Copies the card once, read-only, and can carry on after a stop or a pulled plug.
- Joins clips that were stored in pieces.
- Saves every good stretch of a damaged video, without re-encoding, and its sound
  separately. Takes the sound from a converted copy if that is better.
- Learns from a sample clip, and remembers cameras.
- Experimental: writes a new index for a clip that lost its own.
- A second copy on another drive, compared byte by byte. Only then can the copy
  of the card be cleared, with a tick and a held button.
- The converter now notes a checksum of every original, so a rescued file can be
  proven identical.
- Tests: `tests/test_rescue.py`.

### Fixed
These were in 6.0 as well, so please update.
- One or two frames missing from a converted video could pass as Good.
- Sound was compared as mono below 4 kHz. A dead or swapped channel, or missing
  treble, could pass as Good. Each channel is now compared, and the treble too.
- A `state.json` or a link prepared by someone else could make h265er move or
  overwrite files outside the chosen folder.
- On drives without a safe rename (NFS, ntfs-3g), a file that another program
  created at the same moment could be overwritten.
- File names can no longer send control codes to the terminal.

## [6.0] — h265er

A complete rework of `h265_batch.sh`, under a new name.

### Changed
- One command, `h265er`, for the window and the terminal. `h265_batch.sh` is gone.
- A new window in Qt Quick: film strip, wipe comparison, hold to swap, drag and
  drop, find, light and dark mode, full keyboard use.
- Shorter words. Folders are `_h265 new` and `_h265 old`. Folders made by 5.x
  keep working under their old names.

### Fixed
- A file name that is too long, or a write error, ended the whole batch.
- A file with "[error]" in its name was reported as damaged.
- A full drive marked files as failed. It now stops and says so.
- After a drive was unplugged, the batch went on and left a folder at the
  empty mount point.
- "Wouldn't get smaller" was final. "Retry failed" now tries those again, since
  the other encoder may manage it.
- Damaged records are refused with a clear message.

## [5.1] — Loopholes closed

Found by trying to break 5.0. None of them could delete an original.

### Fixed
- Sound was only compared by loudness, so garbled or out-of-sync sound could pass.
- A dark scene turned black, a wrong aspect ratio and a wrong speed could pass.
- A new video with the same name as one replaced earlier was shown as "Replaced".
- Lost records plus a reused name could block the whole folder.
- An undo that hit a name clash took the converted file away and left a gap.
- One unreadable name or vanished file ended the whole batch.
- Ctrl+C at the wrong instant could lock the program up.
- ffmpeg kept running if the program was killed.

### Added
- The check tests itself before each batch, with planted faults.
- Stops an encoder that makes no progress for 15 minutes.
- Stops a conversion once it is no smaller than the original.
- Keeps the computer awake while it works.
- Pauses for a hot drive during a library check too.
- The kernel itself now refuses any move that would overwrite a file.

## [5.0] — Never deletes an original

On 30 Dec 2026, v4 converted 36 clips with `hevc_vaapi`, accepted all 36 broken
results and deleted the originals. Its check only looked at codec and length.

### Changed
- **Breaking:** originals are never deleted. Converted files go into
  `_h265 converted`. Replacing is a separate step that moves originals to
  `_h265 originals` and can be undone.
- Every frame is compared with the original. Any decode error is a failure.
- The encoder is tested on real footage first, with a time and size estimate.
- No automatic switch from GPU to CPU. It stops and tells you.
- Stops after two failed files in a row.
- The engine is now Python (`h265_core.py`). `h265_batch.sh` takes the same
  arguments as before and calls it.
- The drive is found automatically. If its health can't be read, it warns and
  carries on instead of refusing to start.
- All sound tracks are kept, not only the first.
- Files that would lose something (HDR, subtitles, ...) are left alone.

### Added
- A window: `h265_gui.py`.
- A read-only check for damaged files in an existing library.
- Tests: `test_h265.py`.

### Fixed
- After Ctrl+C the lock could stay held for up to 15 seconds.

## [2.1] — Thermal pause/resume

### Changed
- Overheat handling is no longer a hard session-stop. The background temperature
  monitor now sends `SIGSTOP` to the active FFmpeg process at `TEMP_HALT` (default
  50°C) and `SIGCONT` once cooled to `TEMP_RESUME` (default 45°C). No data loss,
  no manual restart — encoding genuinely pauses and resumes around ambient heat.
- FFmpeg is now launched in the background with its PID tracked via a pid file,
  specifically so the thermal monitor can signal it directly.
- Cleanup trap (Ctrl+C) now wakes a SIGSTOP-paused FFmpeg process before sending
  SIGTERM, since a stopped process won't act on TERM until continued.

### Fixed
- Live progress stats (`frame=... fps=... speed=...`) weren't displaying because
  `-loglevel warning` was suppressing them in some FFmpeg builds. Added explicit
  `-stats` flag to force them regardless of log verbosity.
- Removed `-map_metadata:s:v:0` / `-map_metadata:s:a:0` flags — these used a `?`
  optional-stream marker that `-map_metadata` doesn't support (unlike `-map`),
  causing a hard failure on every file (`Trailing garbage at the end of a stream
  specifier`). Global `-map_metadata 0` alone still carries over the container-
  level `creation_time` tag, which is what mattered.

## [2.0] — Filename/resumability rework

### Changed
- **Breaking:** output files now keep the original filename (extension normalized
  to `.mp4`) instead of appending `_h265`.
- Resumability is now based on probing each candidate's actual video codec via
  `ffprobe` rather than checking for a differently-named output file. Since the
  source camera only shoots H.264, any file already reporting `hevc` is treated
  as a completed output — this works correctly across renames, interrupted runs,
  and partially-converted libraries.
- Added `touch -r` to copy the original file's mtime onto the encoded output, so
  file-manager date-sort order matches original recording order.
- Added explicit `-map_metadata 0` to carry over container-level metadata
  (e.g. camera `creation_time`) rather than relying on FFmpeg's implicit default.
- Added optional 3rd argument: session time cap in minutes, so long jobs can be
  run in bounded chunks instead of multi-day unattended sessions.
- Added a naming-collision guard: if a different file already occupies the
  target output name, the candidate is skipped and logged for manual review
  rather than risking an overwrite.
- Added a lockfile to prevent two instances processing the same directory
  concurrently.
- Added a stale-temp-file sweep on startup to clean up partial outputs left by
  hard crashes or power loss (the SIGINT trap only covers Ctrl+C).
- Added a live ETA based on measured throughput from an upfront codec-probe scan
  of pending work.
- Logfile is now persistent (fixed filename, appended across runs) instead of a
  new timestamped file per run.

## [1.0] — Initial release

- Recursive batch H.264 → H.265 (libx265, CRF 18, preset medium) re-encode.
- Per-file ffprobe-based output verification (codec + duration match) before
  deleting the source — not just trusting FFmpeg's exit code.
- SMART pre-flight check (reallocated/pending/uncorrectable sector attributes).
- Background temperature monitor with a hard-stop threshold.
- Free-space check before each file, since source and output share one disk.
- `ionice -c3` / `nice -n19` to minimize system impact during long runs.
- SIGINT/SIGTERM trap to clean up partial output on Ctrl+C.
- Per-file logging (name, original/compressed size, timestamp).
