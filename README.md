# GTA 6 Tips — pipeline source

Live site: https://amaninderpreetsingh.github.io/gta6-tips/

Scrapes Reddit / news / YouTube / Instagram for GTA 6 tips, has Claude distill them, and publishes the site to the public `gta6-tips` GitHub Pages repo (checked out in `site/`, gitignored).

Runs are manual (the 12h launchd job was stopped on 2026-11-21): `cd ~/GTA6-Tips && /usr/local/bin/python3 gta6_tips.py >> run.log 2>&1`.

## Reels shared by DM
Every run also reads the Instagram session account's 1:1 chat with @curator_account (`api-anything call instagram directInbox`, then `directThread thread_key=<key>`) and takes the reels/posts the curator shared there (only the curator's own shares; other chats and groups are ignored): at most 20 not-seen ones per run, oldest first, each looked up with `mediaInfo`. They are curated, so they skip the 14-day age cutoff, the like floor, the GTA 6 caption check, video triage and the Instagram cap, but still go through opt-outs (dropped before any fetch), transcription, the seen list and the tips call, credited to the reel's creator. A failed DM reel (deleted, private, or a photo-only `/p/` post with no video) takes a strike on every run it fails, even when every other video failed too, and its strikes never expire, so it is given up after 3 failed runs. A taken reel (sent, given up, opted out after its lookup, or already seen by a search/watchlist/`--catchup`) is also kept in `state.json` `dm_seen`, which is never pruned, so old shares in the chat never come back. An auth/blocked/rate answer stops Instagram for the run like any other Instagram call; any other DM failure is logged and the run goes on. `--no-llm` lists them without fetching.

## Takedowns / opt-outs
One command per request; each removes the content, blocks it from every later run and `--catchup`, and publishes once (`--no-llm` prints the plan and writes nothing):

```
python3 gta6_tips.py --optout instagram:@user            # or https://www.instagram.com/user/
python3 gta6_tips.py --optout youtube:@handle            # or youtube.com/@handle, youtube:UC…, youtube.com/channel/UC…, youtube:"Channel Name"
python3 gta6_tips.py --optout domain:example.com         # the site and its subdomains
python3 gta6_tips.py --optout https://…                  # one exact video, reel, article or Reddit thread (its /comments/ link, not a /s/ share link)
python3 gta6_tips.py --takedown t-1a2b3c4d [t-…]          # remove these tips and block each source url no other tip cites (shared ones are logged: block them with --optout <url>)
```

A YouTube @handle or channel id is looked up once with yt-dlp (`--flat-playlist --playlist-end 1 -J` on its videos tab) and stored with its channel id and name. The list is `data/optout.json`:

```json
{"entries": [{"kind": "instagram", "value": "user", "user_id": "123", "added": "2026-11-23T12:00:00Z"},
             {"kind": "youtube", "value": "@handle", "channel_id": "UC…", "name": "Channel Name", "added": "…"},
             {"kind": "domain", "value": "example.com", "added": "…"},
             {"kind": "url", "value": "https://www.reddit.com/r/GTA6/comments/abc123/…", "added": "…"}]}
```

Stored tips match a creator by source url or by the pipeline's source names ("Instagram: @user", "YouTube: Name"); a YouTube video whose channel is only learned from the video itself (a search result without a channel id, a `--catchup` link) is fetched once, then dropped before Claude and marked seen. Web enrichment never uses an opted-out page (left out of its prompt; a result citing one takes nothing), and a tip whose steps came from a page that is opted out later is removed whole, since its text may come from that page (a body-only enrichment is not recorded, so such a tip only loses that source).

Add entries with `--optout` rather than by hand: a hand-written `youtube` entry with only an `@handle` (no `channel_id`) blocks only `youtube.com/@handle` links.

A corrupt `optout.json` stops every run and command (logged + notified, nothing changed); fix it by hand.
