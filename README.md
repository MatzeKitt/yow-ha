# YourOwnWeigh for Home Assistant

A Home Assistant integration for [YourOwnWeigh (YOW)](https://github.com/TomAnthony/YourOwnWeigh),
the self-hosted Wi-Fi sync server for Withings scales. It reads the measurements
of your household from YOW's
[readings API](https://github.com/TomAnthony/YourOwnWeigh/blob/main/contracts/readings/v1/README.md)
and exposes them as sensors.

The integration is read-only: it never acknowledges Apple Health sync receipts,
changes users or talks to your scales.

## Features

- One integration entry per YOW server, one device per household member.
- Sensors for every metric the person's scale has delivered so far:
  weight, fat mass, body fat, fat-free mass, muscle mass, water mass, bone
  mass, heart rate, visceral fat index, basal metabolic rate, metabolic age,
  pulse wave velocity and vascular age.
- Each sensor shows the **latest value of that metric**, even when a newer
  weigh-in did not include it (for example, a heart-rate-only group, or a
  person stepping on the scale with shoes on). The attributes `measured_at`,
  `time_trusted`, `scale` and `reading_id` show where it came from.
- A **Last measurement** timestamp sensor per person, useful as an automation
  trigger, and an optional (disabled by default) **Last scale** sensor.
- Sensors for new metrics are added automatically as soon as they first arrive.
- **Past readings are imported** into each sensor's long-term statistics when
  the sensor is created, so the complete history appears in statistics and
  history graphs (see [History import](#history-import)).
- Re-authentication when the Sync API password changes, reconfiguration of the
  server URL, and diagnostics without passwords or body measurements.
- English and German translations.

## Requirements

- Home Assistant 2026.2 or newer.
- A YOW server reachable from Home Assistant, usually via HTTPS. Note that the
  local setup of YOW only exposes the web app on loopback; for Home Assistant,
  use the Cloudflare or Docker deployment, or run Home Assistant on the same
  host.
- The **Sync API password** (Settings in the YOW web app). Unless a separate
  Sync password is set, it is the admin password.

## Installation

### Marketplace (HACS)

1. Go to **Settings → Marketplace** in your Home Assistant.
1. Click on the three vertical dots menu on the upper right corner, choose **Custom repositories**, and add
   `https://github.com/MatzeKitt/yow-ha` with the type **Integration**.
1. Install **YourOwnWeigh**.
1. Restart Home Assistant.

If you use Home Assistant OS (HAOS), you can also use the following button to replace the two first steps:

[![Add Repository](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FMatzeKitt%2Fyow-ha)

### Manual

Copy `custom_components/yourownweigh` into the `custom_components` folder of
your Home Assistant configuration and restart Home Assistant.

## Configuration

1. **Settings → Devices & services → Add integration → YourOwnWeigh**.
2. Enter the server URL (for example `https://yow.example.com`) and the Sync API
   password.
3. Select the people to add right away from the list the server provides.
4. Add more people later with **Add user** on the integration's page.

The list of people requires YourOwnWeigh v0.6 or later. Older servers cannot
list their users, so the setup asks for them instead: enter their numeric user
IDs or unique three-letter names from the YOW web app, separated by commas.

If the server redirects (for example from `http://` to `https://`), the setup
asks for the final address, since credentials are not forwarded across
redirects.

YOW blocks the Sync API after 20 failed password attempts for a while. When
the password changes, Home Assistant asks for the new one instead of retrying.

## Data updates

The integration polls the server every 5 minutes. A refresh requests the 25
newest measurement groups of each person; only on the first refresh, or when a
metric has no known value yet, it pages further back (up to 250 groups).

## History import

When a metric sensor is created (when adding a person, or when a new metric
first arrives), the integration fetches the person's complete history once and
imports every reading measured before the sensor's creation into that sensor's
long-term statistics as hourly mean, minimum, and maximum. Readings from the
time after that are recorded by Home Assistant as usual.

- It runs in the background, once per sensor; a restart does not import again.
  If the server cannot be reached, it is retried on the next start.
- Imported data shows up in the statistics graph card and, for periods beyond
  the recorder's retention, in the history graph. The detailed state history
  (the default 10 days) only begins with the sensor's creation.
- If the sensor's statistics already use another unit (for example, lb), the
  imported values are converted to it.
- It requires the recorder, which is part of the default configuration.

## Development

```sh
python3.13 -m venv .venv
.venv/bin/pip install pytest-homeassistant-custom-component ruff
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

## License

[MIT](LICENSE). This code was written with AI assistance; do whatever you
like with it.

The icon in `custom_components/yourownweigh/brand/` is the smiling-scale
artwork of [YourOwnWeigh](https://github.com/TomAnthony/YourOwnWeigh)
(`design/app-icon/`), which is MIT licensed.

## Disclaimer

This project is not affiliated with YourOwnWeigh or Withings. Withings is a
trademark of Withings SA.
