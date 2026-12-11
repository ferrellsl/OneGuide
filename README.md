# OneGuide

OneGuide builds one XMLTV EPG guide file from Gracenote and your tuners. It combines two sources:

- **Gracenote** (tvlistings.gracenote.com): 5 or more days of listings with descriptions, cast, crew,
  genres and images, but it can miss low-power stations and some ATSC 3.0 channels.
- **Your HDHomeRun tuner's own guide** from SiliconDust: every channel the tuner receives, but only
  about 2-3 days, and no subscription is needed.

Each channel gets Gracenote's listings when Gracenote carries it, and the tuner's guide fills in
the channels Gracenote doesn't. The result is one file that needs no merging. It works with Kodi
(for example with [Direct Tuner PVR](https://github.com/ferrellsl/Direct-Tuner-Suite)), NextPVR,
Jellyfin, Plex, Channels DVR and anything else that reads XMLTV.

OneGuide replaces the usual mix of zap2xml, an HDHomeRun guide grabber and a merge step.

**No HDHomeRun? (new in 1.2)** OneGuide then builds the guide from Gracenote alone, from your
Gracenote lineup. That's the case with no tuner on the network, or only a GTMEDIA ATSC 3.0 tuner (the
HDTV Converter X1 or the HDTV Mate stick, through GT Media Tuner). A GT Media tuner's channel numbers
(108.1) are added as extra names on the matching Gracenote channels (8.1), so Kodi and other programs
find them. GT Media tuners have no SiliconDust guide, so it isn't asked for. See
[Without an HDHomeRun](#without-an-hdhomerun).

**New in 1.3:**

- **An installer** (`OneGuide-1.3-setup.exe`) that asks where the listings come from and where to
  write the guide, then builds it now and every day at 4 AM. No command line needed. See
  [Install it](#install-it).
- **No Gracenote account needed:** give your ZIP code instead and the listings come from
  [TVTV.us](https://tvtv.us), with no sign-in. They're less complete; see
  [Gracenote or TVTV.us](#gracenote-or-tvtvus) for what's missing.
- **With a Gracenote account, TVTV.us steps in by itself** on a day Gracenote fails (a changed
  password, a retired affiliate link, an outage), so the guide never goes empty.

## Gracenote or TVTV.us

Both show the same listings data (TVTV.us gets its listings from Gracenote), for the same stations,
with the same channel numbers. The difference is how much of it each gives you:

| | Gracenote | TVTV.us |
|---|---|---|
| Account | Free account needed | None, just a ZIP code |
| Channels | Your Gracenote lineup (antenna, cable or satellite) | The antenna lineup for the ZIP code |
| Titles, episode names, times | Yes | Yes |
| New, live, premiere and finale flags | Yes | Yes |
| Movie year and genre | Yes | Yes |
| Program descriptions | Yes | **No** (see below) |
| Season and episode numbers | Yes | **No** (see below) |
| Original air date of reruns | Yes | **No** |
| Program and series images | Yes | **No**, only channel logos |
| Genres beyond movie, news and sports | Yes | **No** |
| Ratings (TV-PG and so on) | Yes | **No** |
| Cast, crew and series details (`-D`) | Yes | **No** |
| Favorite channels only | Yes | **No**, every channel in the lineup |
| Days of listings | 5 or more (`-d`) | Up to 8 (`-d`) |
| First run | 10 minutes to an hour with `-D` | About a minute |

**With an HDHomeRun, TVTV.us gets some descriptions back:** wherever the tuner's own guide lists the
same airing, its description, season and episode numbers and image are used. The tuner's guide
covers only the next day or two, so later days have titles only.

What the missing parts mean in practice: in Kodi and other guide software, a TVTV.us program shows its
title, episode name and time, but its information window is mostly empty. Recording works the same.
Series recordings work too, but without season and episode numbers they can't skip episodes you've
already recorded as reliably, and the "new episodes only" rule depends on the new flag alone.

Gracenote is the better choice when you can make the free account. TVTV.us is for people who don't
want an account, or as the automatic backup for Gracenote.

## Before you start: set up a free Gracenote account

OneGuide needs a Gracenote TV listings account. The account is free, and it tells Gracenote which
stations you receive. **Do this first, or OneGuide won't get any listings.**

1. Go to **https://tvlistings.gracenote.com/** in your browser.
2. Choose **Sign in** at the top right, then create an account with your email address and a
   password.
3. While signed in, set your **ZIP code** (or Canadian postal code).
4. Choose your provider. For an antenna and an HDHomeRun, choose the **local broadcast** (over the
   air) lineup.
5. Check that the grid shows your local channels.

The email address and password are what you give OneGuide with `-u` and `-p`. Gracenote uses them
only to find your lineup.

If you mark channels as favorites on the Gracenote site, OneGuide uses only those channels' Gracenote
listings. Add `-a` to use all of them.

## Install it

The easy way on Windows: download `OneGuide-1.3-setup.exe` from the
[Releases page](https://github.com/ferrellsl/OneGuide/releases) and run it.

1. **Choose where the listings come from.** Gracenote: enter your Gracenote email address and
   password (no account yet? Open Gracenote takes you to the sign-up page). Setup checks the login
   and your lineup before going on.

   ![Choosing Gracenote](docs/setup-gracenote.png)

   TVTV.us: enter your ZIP code. Setup checks that TVTV.us has a lineup for it.

   ![Choosing TVTV.us](docs/setup-tvtv.png)

2. **Choose where the guide goes.** OneGuide writes `xmltv.xml` in this folder. Use a folder on this
   computer; share it afterwards if other computers need the guide.

   ![Choosing the guide folder](docs/setup-folder.png)

3. **Install.** Setup builds the guide in the background straight away (about a minute with TVTV.us,
   up to an hour the first time with Gracenote, which fetches every series' details), then every day
   at 4 AM, even with nobody signed in.

Then point your guide software at the `xmltv.xml` file. The Start menu's OneGuide folder has
**Update the TV guide now**, the log of the last update and the guide folder. To add options (such as
`-I` for local images or `--signal`), edit `update-guide.cmd` in the install folder. Running setup
again keeps your choices; choose the other source there to switch.

A Gracenote login is saved where only Windows itself and administrators can read it. Uninstalling
removes it and the daily task.

## Download (without the installer)

Download `OneGuide.exe` from the [Releases page](https://github.com/ferrellsl/OneGuide/releases). It's
one file and needs no installation. It runs on 64-bit Windows 10 and 11.

On Linux or macOS, download `oneguide.py` from the same page and run it with Python 3.9 or later. It
uses only the standard library.

## First run

Open a Command Prompt in the folder where you put `OneGuide.exe` and run:

```
OneGuide.exe -u you@example.com -p yourpassword -D -I images
```

OneGuide finds the tuner on your network, downloads the listings and writes `xmltv.xml` in the same
folder.

- `-D` adds cast, crew, genres and series images. The first run makes one request per series, so it
  can take 10 minutes or more. After that, details are cached for a week and a run takes about a
  minute.
- `-I images` saves every program image and channel logo in the `images` folder, so the guide doesn't
  depend on web addresses. Leave it out to keep web addresses instead.

Then point your guide software at `xmltv.xml`. In Direct Tuner PVR, this is the **XMLTV guide file**
setting.

## Run it every day

Listings change, so run OneGuide once a day. On Windows, put the command in a batch file, for example
`UpdateGuide.bat` in the same folder:

```bat
@echo off
cd /d "%~dp0"
OneGuide.exe -D -I images -u you@example.com -p yourpassword > oneguide-run.log 2>&1
```

Then add it to Task Scheduler:

1. Open **Task Scheduler** and choose **Create Basic Task**.
2. Name it, choose **Daily**, and pick a time such as 4:00 AM.
3. Choose **Start a program** and select `UpdateGuide.bat`.
4. Open the task's **Properties**. On the **Settings** tab, turn on **Run task as soon as possible
   after a scheduled start is missed**.

Each run writes what happened to `oneguide-run.log`.

The batch file holds your Gracenote password, so keep it in a folder only you can read. Alternatively,
set the environment variables `ONEGUIDE_USER` and `ONEGUIDE_PASSWORD` and leave `-u` and `-p` out.

On Linux, use cron, for example:

```
0 4 * * * cd /home/me/guide && python3 oneguide.py -D -I images >> oneguide-run.log 2>&1
```

## Options

| Option | What it does |
|---|---|
| `-u`, `-p` | Gracenote email address and password. Or set `ONEGUIDE_USER` and `ONEGUIDE_PASSWORD`. |
| `--source SOURCE` | Where listings come from: `gracenote` (needs `-u` and `-p`), `tvtv` (TVTV.us, needs a ZIP code) or `auto`: Gracenote, with TVTV.us whenever Gracenote fails. Default `auto`. |
| `--zip ZIP` | ZIP code for TVTV.us. With a Gracenote login, it defaults to the account's ZIP code once a run has signed in. |
| `--check-tvtv` | Check that TVTV.us has an antenna lineup for `--zip`, then stop. |
| `-d DAYS` | Days of listings. Default 5 (TVTV.us: up to 8). |
| `-t ADDRESSES` | Tuner addresses, separated by commas. Only needed for tuners that aren't found automatically, for example on another subnet. An address with no port tries port 80, then 5004 (GT Media Tuner's port). With `-t`, only the tuners given are used. |
| `-o FILE` | Output file. Default `xmltv.xml`. |
| `-D` | Add cast, crew, genres and series images. |
| `-I FOLDER` | Download all images to this folder and use them in the guide. |
| `--image-path PATH` | With `-I`, the folder name to write in the guide, such as a network share like `\\server\guide\images`, so other computers can show the images. |
| `-W WIDTH` | Width to ask Gracenote for program images. Default 720. `0` gets the originals, which can be several MB each. |
| `-A "new live"` | Add ` *` to the titles of new or live programs. |
| `-a` | Use all Gracenote channels, not only your favorites. |
| `-c FOLDER` | Cache folder. Default `cache`. |
| `--no-gracenote` | Use only the tuner's guide. Needs no Gracenote account. |
| `--use-tuner LIST` | Channels that always use the tuner's guide, such as `35.3,44.3`. |
| `--use-gracenote LIST` | Channels that use Gracenote even when its listings disagree with the tuner's. |
| `--signal` | Tune each station on every run and leave out the ones that don't come in well. See [Leaving out weak stations](#leaving-out-weak-stations). |
| `--min-quality PCT` | With `--signal`, the signal quality a station needs to count as good. Default 0 (it only has to lock). |
| `--min-good PCT` | With `--signal`, the share of remembered runs a station must be good in. Default 50. |
| `--signal-atsc3` | With `--signal`, test ATSC 3.0 stations too. By default they're always kept. |
| `--keep LIST` | Stations or channels always kept, such as `14` or `14.1,14.2`. |
| `--drop LIST` | Stations or channels always left out, such as `22` or `42.9,42.10`. |
| `--tuner-days DAYS` | Days to ask the tuner's guide for. Default 3; SiliconDust usually has about 2. |
| `-S SECONDS` | Wait between requests. |
| `-r TRIES` | Tries per request. Default 3. |
| `-q` | No progress output. |

## Without a Gracenote account

```
OneGuide.exe --source tvtv --zip 85208
```

TVTV.us shows the same antenna lineup as Gracenote's local broadcast lineup for that ZIP code, and
the same station IDs and channel numbers, so channels are matched just as they are with Gracenote.
It's one request per station per day, about 15 seconds for a full lineup. See
[Gracenote or TVTV.us](#gracenote-or-tvtvus) for what's missing; `-D`, `-a` and `--affiliate` don't
apply to it.

With `--source auto` (the default), a Gracenote run that can't sign in or gets no listings uses
TVTV.us instead, with `--zip` or the ZIP code of the Gracenote account from an earlier run.

## How channels are matched

Channels come from your tuner's lineup, and each one is written with its channel number, such as
`3.1`, as its ID and display name. For each channel, OneGuide:

1. Looks for a Gracenote station with the same channel number.
2. Otherwise matches the station ID. This is how ATSC 3.0 simulcasts such as 103.1 get the full
   listings of 3.1.
3. Compares the titles from both sources, if both have listings. If they mostly disagree, Gracenote's
   entry is probably out of date, so OneGuide uses the tuner's guide and says so in its output. Use
   `--use-gracenote` or `--use-tuner` to decide a channel yourself.
4. Fills any gaps in Gracenote's listings from the tuner's guide.

Channels that Gracenote lists but your tuner doesn't receive are left out.

With more than one tuner, OneGuide uses the channels of all of them; a channel number two tuners share
is listed once. An ATSC 3.0 channel with no station ID to match (from a GT Media tuner, say) also
matches Gracenote's ATSC 1.0 number: 108.1 gets 8.1's listings, when the titles agree.

## Without an HDHomeRun

When no HDHomeRun is found, OneGuide doesn't stop. The guide comes from Gracenote alone:

- **The channels are your Gracenote lineup:** your favorites, or every channel with `-a`, numbered as
  Gracenote numbers them. Set the lineup (ZIP code and provider) at tvlistings.gracenote.com as
  described in [Before you start](#before-you-start-set-up-a-free-gracenote-account).
- **A GT Media tuner on the network adds its channel numbers.** Its ATSC 3.0 channels (103.1, 108.1)
  become extra names on Gracenote's matching channels (3.1, 8.1), so Kodi, NextPVR and others match
  them. A GT Media channel Gracenote doesn't carry is named in OneGuide's output and left out.
- **`--signal` is skipped,** since it tests an HDHomeRun's channels. Use `--drop` to leave out
  channels you can't receive.
- **`--no-gracenote` can't be used,** since there's no tuner guide to use instead.

When Gracenote lists two stations under one channel number (low-power stations in different areas, for
example), OneGuide keeps the first and says so.

## Leaving out weak stations

A channel scan keeps every station the tuner caught at that moment, including distant low-power
stations that only come in on a good night. With `--signal`, OneGuide tunes one channel of each
station on every run for a few seconds and reads the tuner's signal strength and quality. A station
counts as good when it locks, its picture is clean, and its quality is at least `--min-quality`.

The last 14 results for each station are kept in the cache folder (`signal.json`), and a station is
left out when it was good in fewer than `--min-good` percent of them, so one bad night doesn't remove
it. If every tuner is busy, the station keeps its earlier results. The output lists each station's
readings, which helps in choosing `--min-quality`; 60 is a good start for leaving out fringe stations.

ATSC 3.0 stations are kept without testing, since their signals tend to come and go. Encrypted (DRM)
channels can't be tuned by OneGuide, so they're kept too. Use `--drop` to leave either out.

## Build from source

```
pip install pyinstaller
pyinstaller --onefile --name OneGuide --console oneguide.py
```

The program is in `dist`.

## Notes

- Gracenote's listings are for personal use. Don't redistribute the files OneGuide makes.
- OneGuide asks an HDHomeRun for its guide the same way the HDHomeRun app does. It needs no
  SiliconDust DVR subscription.
- Gracenote slows down clients that make many requests quickly. If you see "server busy, waiting",
  OneGuide is backing off and will carry on.

## License

MIT. See [LICENSE](LICENSE).

OneGuide is an independent project. It isn't affiliated with or endorsed by Gracenote, Nielsen,
SiliconDust or GTMEDIA. HDHomeRun is a trademark of SiliconDust USA Inc.
