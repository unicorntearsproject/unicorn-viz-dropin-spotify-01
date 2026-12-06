# spotify-01 Troubleshooting

Owner: Drop-in Maintainers
Status: active
Last updated: 2026-12-05

## Subsystem Not Loading

- Confirm `[spotify].enabled = true`.
- Verify `playerctl` is installed (`command -v playerctl`).
- Check app logs for `SpotifyController` warnings.

### Windows Note

- `spotify-01` is not currently a Windows-native backend.
- The current implementation shells out to `playerctl`, which expects an
  MPRIS-compatible media player session.
- On Windows, that means there is no single missing package to install and be
  done; the missing piece is a Windows media-session backend implementation.
- For Windows today, use `[spotify.web_api]`: without playerctl the Web API
  poll fills title, artist, album, play state and progress (every
  `poll_interval_s`, so position updates in steps).  Ads and gaps show no
  title.

## Web API Auth Not Ready

- Confirm `[spotify.web_api].enabled = true`.
- Confirm `client_id` is set.
- Confirm the configured redirect URI exactly matches the Spotify app settings.
- Auth shows NEEDS AUTH after working before: the login was revoked or the
  refresh token was refused.  Polling has stopped; log in again (Ctrl+Alt+S or
  the Control Room AUTH button).
- Auth shows AUTH PORT BUSY: another program holds the redirect URI's port
  (default 43879).  Close it and log in again.

## No Track Metadata

- Ensure Spotify desktop app is running.
- Confirm MPRIS player name matches `[spotify].player`.
- Try `playerctl --player=spotify metadata` manually.

## Auto VJ Not Reacting To Track Changes

- Confirm Auto VJ is enabled.
- Confirm Spotify status is `playing` (not paused/stopped).
- Check Auto VJ decision logs for `*_SPOTIFY` effect swap markers.
