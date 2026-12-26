# Alternatives

Checked in December 2026 by reading the source code of these projects. None of them was run,
and we may have missed something: corrections are welcome.

## Which one to choose

| You want | Consider |
|---|---|
| Home Assistant entities with little hardware (ESP32) | [optov](https://github.com/gismo2004/optov), [esphome_vitohome](https://github.com/SoulSolistice/esphome_vitohome), [esphome_vitoconnect](https://github.com/dannerph/esphome_vitoconnect) (readings only) |
| MQTT from a USB Optolink cable, without `vcontrold` | [viessmann-optolink2mqtt](https://github.com/f18m/viessmann-optolink2mqtt) |
| To keep a Vitoconnect and ViCare working alongside | [optolink-splitter](https://github.com/philippoo66/optolink-splitter), [optolink-bridge](https://github.com/kristian/optolink-bridge) (readings only) |
| `vcontrold` packaged as a Home Assistant add-on | [homeassistant-vcontrol](https://github.com/Alexandre-io/homeassistant-vcontrol) |
| An E3-generation appliance | [open3e](https://github.com/open3e/open3e) |
| No local hardware | the [ViCare integration](https://www.home-assistant.io/integrations/vicare) of Home Assistant (cloud) |
| MQTT over `vcontrold`, with any command and Docker images | [vcontrold-mqttd](https://github.com/tma/vcontrold-mqttd) |
| Your own program on `vcontrold` | [vcontrold](https://github.com/openv/vcontrold) and its `vclient` |
| **A definite outcome for each command, over `vcontrold`** | **Boilerack** |

These projects cover more boilers and many more data points than Boilerack, which has ten
readings, four writable values and one reference installation. Several are easier to
install.

## What Boilerack shares with others

- **Reading back after a write**: also done by optov, esphome_vitohome, optolink2mqtt,
  optolink-splitter and [viessmann-optolink](https://github.com/jestempablo/home-assistant-viessmann-optolink),
  among others.
- **Refusing out-of-range values**: also done by optolink2mqtt, viessmann-optolink and
  others.

## What we did not find elsewhere

The *combination* of the following, in one MQTT interface:

- an identifier chosen by the sender and carried by every answer;
- an expiry date, checked again just before writing;
- a repeated message that does not write twice;
- a machine-readable final verdict that depends on the value read back, with a typed reason
  when it is negative.

That is what Boilerack is for. If you do not need it, one of the projects above will
probably serve you better.

## With a Vitoconnect

Boilerack uses `vcontrold`, which needs the Optolink interface for itself. It has not been
tested together with a Vitoconnect or a splitter.
