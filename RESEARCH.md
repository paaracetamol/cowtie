# CowTie research notes (raw findings)

These are the raw figures and findings behind `ARCHITECTURE.md`, collected on 2026-11-28. **Every number here comes from a datasheet, a vendor doc or a forum. Measure it on the real board before trusting it.** Figures marked *(forum)* are anecdotal.

## ESP32 power
- Deep sleep with a timer or RTC IO wake source averages **~6 µA** (chip only). Touch-pad wake is about 36 µA. [Espressif low-power guide]
- Third-party figures put chip-level deep sleep at 10–150 µA, depending on which RTC blocks stay on. Keeping the **ULP running costs about 100–150 µA**. [JLCPCB]
- In deep sleep, the CPUs, most RAM and the APB-clocked peripherals are off. The ULP, RTC controller and RTC peripherals can stay on. [ESP-IDF sleep modes]
- **RTC slow memory** (variables marked `RTC_DATA_ATTR`) stays powered and survives deep sleep. This can be overridden with `esp_sleep_pd_config()`. [ESP-IDF]
- Pull-up and pull-down resistors keep drawing current in deep sleep. [ESP-IDF]
- Dev boards (USB-UART bridge, AMS1117 LDO, power LED) typically draw **5–15 mA** while "asleep". (general knowledge)
- Awake at 80 MHz without the radio: ~20–30 mA. Wi-Fi TX peaks at 100–240 mA. (datasheet range)

## ESP32 Wi-Fi connect time
- A **static IP** skips DHCP and saves **500–1500 ms** per wake. [applied-ee]
- DHCP takes about 1000–1050 ms with WPA. *(forum)*
- **Saving the BSSID and channel** in RTC memory skips the scan and saves 200–500 ms. [applied-ee]
- A static IP plus a saved BSSID gets a connect in **~0.2 s**. *(forum, ESPHome)*
- Save the IP, mask and gateway from the first DHCP lease in RTC memory and reuse them. *(forum)*
- Connect times vary a lot between modules: 200 ms vs 1060 ms with the same code. *(forum)*
- If the AP isn't on the expected channel, the ESP repeats active scans every ~130 ms until timeout, which wastes power. *(forum)*
- The security handshake takes a large share of the connect time. *(forum)*
- No published mJ-per-connect figure was found. Estimate it as connect time × ~120 mA average.

## GNSS (u-blox M10 class)
- **PSMCT** (cyclic tracking power save) uses about 50% less power and suits fix intervals of **0.5–10 s**. The receiver stays on between fixes. [u-blox M10 summary, LENA-R8 doc]
- Hot start takes ~1 s. [MAX-M10 summary]
- Tracking uses less power than acquisition. A fast fix means lower total energy. [u-blox white paper]
- **Backup mode:** draws a fraction of operating power and keeps time and navigation data for a fast restart. Hardware backup works by switching the main supply off while V_BCKP stays on. [u-blox]
- **Without a backup supply, every power-up is a cold start.** (This is M8 guidance; confirm it for M10.)
- Ephemeris is valid for about 2–4 h. After that, a fix needs about 30 s or AssistNow data. (general knowledge)
- Exact backup current in µA wasn't found. Check the module's datasheet or integration manual.

## Accelerometer (LIS3DH)
- It has inertial wake-up and free-fall interrupts, plus a **32-level FIFO** that reduces host processor involvement. [ST AN3308]
- **Activity/inactivity mode:** enabled by writing a non-zero threshold to `ACT_THS`. The return-to-sleep time is set in `ACT_DUR`. While inactive it drops to 10 Hz low power at **~3 µA**. *(ST forum, ST employee)*
- One user ran at 1 Hz low power all the time and measured **~2 µA**. *(forum, unverified)*
- **Pitfalls:** the FIFO watermark and wake-up interrupts can interact. One user's setup worked only after an interrupt-driven 32-sample FIFO read. Interrupt polarity and the `INT2_SRC` register confuse people. *(forum)*
- Alternatives with more on-chip intelligence: LIS2DW12, and the LSM6DSOX with its machine-learning core. (general knowledge)

## LoRa / LoRaWAN
- SX1262 TX at 14 dBm draws ~45 mA. Sleep is under 1 µA. (datasheet range)
- EU868 has a **1% duty cycle** per sub-band.
- TTN fair use allows **30 s of uplink airtime per device per day and 10 downlinks per day**.
- Maximum payload is ~51 B at SF10 and ~222 B at SF7.
- Rural range is roughly 15–20 km. [Murata, IDEA.md]

## Cattle studies (from IDEA.md)
- GPS plus an accelerometer classifies resting, grazing, travel and rumination with over 90% accuracy. [Cunningham 2024]
- Measured daily distance falls by about 4 km as the GPS interval goes from 10 s to 15 min.
- A LoRaWAN collar with GNSS, an accelerometer and a temperature sensor, reporting every 15 min, lasted about 4 months. A solar version was self-sustaining. [Schulthess 2024]
- Collar data combined with pasture maps shows where cows rest, ruminate and graze. [Riaboff 2020]

## Battery model results (2600 mAh × 80% usable)
| Strategy | Avg current | Life |
|---|---|---|
| Wi-Fi + GNSS every 5 min (**PoC**) | ~1.8 mA | ~47 days |
| GNSS 5 min + LoRa 15 min | ~0.25 mA | ~11 months |
| Same + adaptive GNSS when the cow is resting | ~0.16 mA | ~18 months |
| Dev board, worst case (~10 mA average) | 10 mA | ~8 days |

The PoC needs only a few days, so any of these works. The production target is 6 months, which requires < 0.47 mA average on 2600 mAh, or < 1.8 mA on a 10 Ah pack.

## Sources
- [Espressif low-power guide](https://docs.espressif.com/projects/esp-iot-solution/en/latest/low_power_solution/esp32_lowpower_solution.html)
- [Espressif deep-sleep current test](https://docs.espressif.com/projects/esp-iot-solution/en/latest/low_power_solution/deep-sleep_current_test.html)
- [ESP-IDF sleep modes](https://docs.espressif.com/projects/esp-idf/en/v4.4/esp32s3/api-reference/system/sleep_modes.html)
- [JLCPCB: ESP32 power consumption](https://jlcpcb.com/blog/esp32-power-consumption-explained)
- [applied-ee: Wi-Fi power management](https://applied-ee.github.io/embedded/docs/networking/wifi/wifi-power-management/)
- [applied-ee: station mode](https://applied-ee.github.io/embedded/docs/networking/wifi/station-mode/)
- [esp32.com: slow Wi-Fi connection](https://esp32.com/viewtopic.php?p=18736)
- [u-blox low-power tracking white paper](https://content.u-blox.com/sites/default/files/Low-power-tracking-applications_WhitePaper_UBX-21014570(1).pdf)
- [u-blox MAX-M10 product summary](https://content.u-blox.com/sites/default/files/MAX-M10_ProductSummary_UBX-20017987.pdf)
- [u-blox SAM-M10Q integration manual](https://content.u-blox.com/sites/default/files/documents/SAM-M10Q_IntegrationManual_UBX-22020019.pdf)
- [ST LIS3DH app note AN3308](https://cdn.sparkfun.com/assets/learn_tutorials/5/9/6/LIS3DH_AppNote_DocID_18198rev1.pdf)
- [ST community: LIS3DH activity/inactivity](https://community.st.com/t5/mems-sensors/lis3dh-activity-inactivity-detection/m-p/437162)
- [Schulthess et al. 2024](https://arxiv.org/abs/2406.06245)
