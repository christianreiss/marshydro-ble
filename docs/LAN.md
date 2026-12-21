# Archive pointer to the earlier LAN investigation

On 22 November 2026, direct LAN access to the MH-CB43 was ended as a project goal. On the examined device with firmware 3.8, fresh climate and device states arrived over Bluetooth. A fresh response via a local broker of our own was not demonstrated on the device. The supported entry point leads to the BLE receiver. [Reproduction](GETTING_STARTED.md)

The last state with the Ethernet measurement report, firmware comparison, network tools and associated tests is contained as commit `4884d0bad64821d84208016c3664f12565c5bdcf` in the complete Git bundle. You can read the report in a clone while your working directory stays on the current state.

```bash
git show 4884d0bad64821d84208016c3664f12565c5bdcf:docs/LAN.md
```

The source archive contains the current Bluetooth version. For the historical investigation, you need a clone with history. [Opening the archive and bundle](OFFLINE.md)
