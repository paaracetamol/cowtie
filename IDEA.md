# CowTie: a smart collar for connected cattle farming

> **CowTie is a low-cost, 3D-printed smart collar that tracks each cow's location, activity and temperature, giving farmers and vets a live dashboard and an AI that learns each animal's normal behaviour and alerts them the moment something changes.**

## What it is

CowTie is a 3D-printed collar that turns every cow on a farm into a source of live data. Each collar holds a small, low-cost electronics package:

- **ESP32 microcontroller**, the "brain" of the collar
- **3.7 V, 2600 mAh Li-ion battery** with a **3.3 V regulator**
- **GNSS module** (GPS/Galileo) for location and altitude
- **NTC thermistor** for temperature

Every 5 minutes, the collar wakes up, takes readings and sends them over Wi-Fi to a central server. Between readings it sleeps to save battery.

## What it does

The data goes into a web dashboard. Anyone on the farm can open it and see:

- **Where every cow is**, on a map of the farm, with reasonably accurate positions
- **A profile for each animal**: name, age, breed and any other records
- **Behaviour statistics over time**: distance walked per day, time spent resting or lying down and where, and the spots each cow visits most (a "heatmap" of its favourite places)

## Why it matters

**For the farmer:** less time spent searching for animals, and instant alerts when something is off.

**For vets:** objective, continuous data on how much each cow walks, stands and lies down. Changes in these patterns are often the first sign of lameness, illness, heat or an upcoming calving. Today vets usually get this information only from occasional visual checks.

**AI per cow:** because each animal's normal routine is recorded, CowTie can train a small anomaly-detection model *for each individual cow*. Instead of comparing every cow to a generic average, the system learns what is normal for *her*, and flags things like:

- a cow that has stopped moving, or is moving much more than usual
- a cow outside the farm boundary, or missing from the data entirely
- sudden changes in resting time or temperature

The research supports this approach. Combining GPS with at least one accelerometer measurement gives over 90% accuracy when classifying resting, grazing, travel and rumination in free-ranging cattle (Cunningham et al., 2024). Combining collar data with pasture maps also shows where cows choose to rest, ruminate and graze, for example resting under trees (Riaboff et al., 2020). That is the same "favourite places" insight CowTie aims to give.

## Features we could add

### Hardware
- **Accelerometer/IMU** (e.g. MPU6050, LIS3DH, around €1–3). This is the most important addition. GNSS alone can't reliably tell lying from standing still. An accelerometer can tell lying, standing, walking, grazing and even rumination (chewing the cud) apart. Low rumination is a classic early sign of illness.
- **LoRa radio** alongside or instead of Wi-Fi (see the notes below)
- **Small solar panel** on top of the collar for longer battery life
- **Buzzer or LED** to help find a cow in the dark or in a barn
- **BLE beacon** for locating cows indoors, where GNSS doesn't work

### Software and analytics
- **Geofencing:** alerts when a cow leaves a defined area, and later "virtual fences" to rotate pastures
- **Heat (oestrus) detection:** cows in heat move noticeably more, so this helps with breeding timing
- **Calving prediction:** restlessness and isolation from the herd before calving
- **Lameness detection:** reduced walking and longer lying times
- **Heat-stress index:** collar temperature combined with local weather data
- **Social behaviour:** which cows stay together, and which one is isolating herself (often a sign of sickness)
- **Grazing map:** which areas of the pasture are over- or under-used
- **Health log per cow:** vaccinations, treatments, weight and vet notes linked to the sensor data
- **Push notifications** to the farmer's phone, and data export (CSV/PDF) for vets

## Technical notes to address

1. **Wi-Fi range and power.** Wi-Fi covers only a few hundred metres per access point and uses a lot of power on the ESP32. LoRa reaches roughly 15–20 km in rural areas and uses very little power. A good middle ground is LoRa for the regular reports, with Wi-Fi only near the barn for bulk uploads or firmware updates.
2. **Battery life.** For reference, one research collar with GNSS, accelerometer and temperature sensing, sending data every 15 minutes over LoRaWAN, lasted about 4 months (Schulthess et al., 2024). Over Wi-Fi every 5 minutes, CowTie will likely last much less, so deep sleep and smart reporting will be key. Smart reporting means reporting more often only when the cow is moving.
3. **Report interval.** The interval affects accuracy: measured daily travel distance dropped by about 4 km as the GPS fix interval went from 10 s to 15 min. Taking short accelerometer readings locally and sending only a summary every 5 minutes gives good accuracy without draining the battery.
4. **Temperature.** An NTC on a collar measures skin and air temperature, not body temperature. It's useful for trends and heat stress, but it isn't a fever thermometer.

## References

- Cunningham et al. (2024), *In search of an optimal bio-logger epoch and device combination for quantifying activity budgets in free-ranging cattle*, Smart Agricultural Technology. https://doaj.org/article/cb920aaf1fc444dd8f6073db3dc25378
- Riaboff et al. (2020), accelerometer + GPS behaviour vs. pasture characteristics, Sensors 20(17):4741. https://doi.org/10.3390/s20174741
- Schulthess et al. (2024), self-sustainable LoRaWAN cattle tracker. https://arxiv.org/abs/2406.06245
- Murata, *How LoRa technology is revolutionizing livestock monitoring*. https://www.murata.com/en-eu/s/blog/how-lora-technology-is-revolutionizing-livestock-monitoring-and-enabling-smarter-farming-practices.html
