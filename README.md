# InkyPi-Weather-Clothing-Suggestion

*Clothing Advisor* is a plugin for [InkyPi](https://github.com/fatihak/InkyPi) that shows the "feels like" weather for the school day on the left and kid-friendly clothing suggestions (pants or shorts, hoodie, jacket, hat, gloves, rain gear) on the right.

## Screenshot

Add a photo of your display here.

## APIs used (no keys, free)

- [Open-Meteo](https://open-meteo.com/en/docs): forecast and city geocoding. Free for non-commercial use, no API key.
- [Zippopotam.us](https://zippopotam.us/): US zip code to latitude/longitude. Free, no API key.

## Installation

### Option A: copy the folder to the Pi (works without GitHub)

1. On your computer, unzip the download so you have the `clothing_advisor` folder.
2. Copy it to the Pi:
   ```
   scp -r clothing_advisor <user>@<pi-hostname>.local:~/
   ```
3. SSH into the Pi and move it into InkyPi's plugin folder:
   ```
   ssh <user>@<pi-hostname>.local
   cp -r ~/clothing_advisor ~/InkyPi/src/plugins/
   ```
4. Restart the service:
   ```
   sudo systemctl restart inkypi.service
   ```
5. Open the InkyPi web UI, choose **Clothing Advisor** under Plugins, enter a zip code or city, and click **Update Now**.

### Option B: install from GitHub with the InkyPi CLI

1. On the Pi:
   ```
   inkypi install clothing_advisor https://github.com/gatheraroundfolks/InkyPi-Weather-Clothing-Suggestion
   ```
2. Restart: `sudo systemctl restart inkypi.service`

### Check logs if something fails

```
journalctl -u inkypi.service -n 50 --no-pager
```

## Settings

| Setting | Meaning |
|---|---|
| Zip code or city | `53005`, `Madison, WI`, or `Paris, France` |
| Units | Fahrenheit or Celsius (display only) |
| School outdoor time | Hours used for the "feels like" summary (default 7 AM to 4 PM) |
| Shorts temperature | Feels-like at or above this means shorts (default 60 F) |

After the school end time, the display switches to tomorrow's forecast.

## Changing the clothing rules

All thresholds (hat, gloves, scarf, rain chance, wind, UV) are constants at the top of `clothing_advisor.py`. The top/bottom tiers are in `build_advice()`.

## Status

Work in progress, maintained by the author.
