<div align="center">
	<img height="100" src=".github/docs/logo.png" alt="Nanoleaf Segments logo" />
	<h1>Nanoleaf Segments</h1>
	<img src=".github/docs/divider.png" alt="" />
</div>

A mainly vibe-coded integration for [Home Assistant](https://www.home-assistant.io) that controls the individual segments of Nanoleaf lights. I use it with a Philips TV and [diyHue](https://diyhue.org) for ambient lighting.

## 🚀 Getting Started

1. Install the integration with [HACS](https://hacs.xyz): add `https://github.com/EinsEli/nanoleaf-segments` as a custom repository, then search for "Nanoleaf Segments".

   Without HACS, copy the folder `custom_components/nanoleaf_segments` into the `custom_components` folder of Home Assistant.

2. Restart Home Assistant.
3. Go to **Settings** > **Devices & services** > **Add integration** and choose "Nanoleaf (Segments)".
4. Enter the IP address and pair the device. Hold the power button of the controller for 5 to 7 seconds until the lights flash, or enter an existing token.

## 💡 Groups

Groups control several segments at once, which is faster than changing each one. They are created automatically if you choose so during the setup.

Open the options of the integration to create and edit groups. You can light up single segments there to find out which one is which.

## 🔌 Action

`nanoleaf_segments.set_multiple_segments` sets the colors of many segments in one request, for example for ambient lighting:

```yaml
action: nanoleaf_segments.set_multiple_segments
data:
  entity_id: light.<your-nanoleaf>
  segment_colors: { 0: [255, 0, 0], 1: [0, 255, 0], 2: [0, 0, 255] }
  transition: 0
```

## 📖 Disclaimer

This project is not affiliated with Nanoleaf or Home Assistant.
