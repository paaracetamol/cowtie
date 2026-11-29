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

## Behaviour and health models (2026-11-28/29)
How each finding was used is in README "Models".
- **Leave-one-animal-out is the honest test.** Random window splits put the same cow in train and test and overstate
  accuracy. Our old model measured 0.896 that way and 0.94 with the new one (WASP-lab data, 10 cows).
- **HMM / temporal smoothing:** Williams et al. (2017, Comput. Electron. Agric.) improved GPS-based
  grazing/resting/walking accuracy in Holsteins from 0.85 to 0.94 with an HMM over the classifier's output. A
  2026 comparison of post-processors across 15 accelerometer datasets from 13 species found no single winner;
  Bayesian smoothing averaged +6.4% F1. Here, an online HMM forward filter gave +1.2 points accuracy and +4 F1
  points on walking.
- **Neck accelerometers:** lying vs standing still is hard at the neck (F1 ~0.5 here; MmCows 0.70–0.76). Gait
  periodicity at ~1–2 Hz separates walking from grazing.
- **Circadian rhythm:** Veissier et al. (1989) found that a cow's activity rhythm changes early with disease or oestrus.
  Wagner et al. (2020, Comput. Electron. Agric.) used ML on predicted normal behaviour under subacute ruminal acidosis:
  the rhythm is less marked from ~2 days before clinical signs. Wagner et al. (2021) report a 95% detection rate
  for rhythm anomalies due to reproduction or disease and 60–70% for stress events, with under 20% false
  positives, over ~120,000 cow-days (CowView positioning data, housed cows). The MDPI/INRAE ML work reports a
  56–86% chance of flagging at least one 24 h series around a disease, oestrus or calving, 1–2 days before
  caretakers. Diurnality also drops with disease in calves (Sci. Rep. 2025).
- **Control charts (SPC):** EWMA/CUSUM on activity for oestrus and lameness detection. A pedometer study of 373
  cows reached 77.5% sensitivity / 99.6% specificity with a neural network, and the univariate EWMA chart alone
  did worse. A wavelet-filtered CUSUM for lameness had 40–48% block sensitivity, and the self-starting
  version 47–64%. A CUSUM on sow feeder data caught oestrus at 59–75% and lameness at 41–70% sensitivity, with
  high specificity. In calves, CUSUM on feeding data didn't beat stockpeople. Takeaway: single-metric charts are
  modest, and combining indicators matters. That's why the sickness index combines metrics before the CUSUM.
- **Sickness behaviour** (Hart 1988): sick animals rest more, eat and move less and run fevers, all together.
  Health-index scores combining rumination and activity (Stangaferro et al. 2016) use this.
- **What would help most next:** a rumination signal. It is the most consistently reported early marker, but it
  needs a jaw or sound sensor that the PoC collar doesn't have.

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
- [Wagner et al. 2020: ML to detect behavioural anomalies under SARA](https://violaineantoine.github.io/papers/journal/wagner2020machine.pdf)
- [Wagner et al. 2021: circadian rhythm anomalies (HAL)](https://hal.inrae.fr/hal-03663748/document)
- [INRAE: discriminating pathological, reproductive and stress conditions from activity data](https://www.inrae.fr/en/news/discriminating-pathological-reproductive-stress-conditions-cows-using-machine-learning-sensor-based-activity-data)
- [Early modification of circadian activity with disease or estrus](https://agris.fao.org/search/en/records/65df185f0f3e94b9e5d4fe99)
- [Diurnality decreases with disease in dairy calves (2025)](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC12297463/)
- [Control charts and neural networks for oestrus detection](https://dl.gi.de/items/b4477ea1-b56a-4e99-ab4b-1835ed4a3d3e/full)
- [Wavelet + CUSUM lameness detection](https://www.bohrium.com/paper-details/detection-of-mastitis-and-lameness-in-dairy-cows-using-wavelet-analysis/813301483444371457-1557)
- [Sow feeder CUSUM for oestrus and lameness](https://agris.fao.org/search/en/records/65df64e30f3e94b9e5d81e84)
- [Statistical control charts in livestock management](https://www.cambridge.org/core/journals/journal-of-agricultural-science/article/statistical-control-charts-as-a-support-tool-for-the-management-of-livestock-production/0E4F3A9AC0E00F50035D30C6BED47E0E)
- [Refining accelerometer behaviour classifications with post-processing](https://research.usc.edu.au/esploro/outputs/journalArticle/Refining-AccelerometerBased-Animal-Behaviour-Classifications-With/991250416202621)
- [Behavioural classification of cattle with neck collars](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC8951529/)
- [WASP-lab db-cow-walking dataset](https://github.com/WASP-lab/db-cow-walking)
