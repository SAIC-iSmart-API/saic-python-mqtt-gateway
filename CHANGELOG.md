# Change Log

## 0.14.0

### Added

* Add `SAIC_STATUS_TIME_DRIFT_ACTION` (`--saic-status-time-drift-action`) to
  choose what happens when the vehicle status time differs by more than 15
  minutes from the current time. `reject` (default, as before) drops the whole
  response. `drop-gps` keeps the vehicle data and discards the GPS position of
  that response, also for ABRP and OsmAnd. It also accepts stale data, so use it
  only if GPS jamming corrupts the timestamps. The drifted status time is not
  recorded as the last live status time (#545).

* Add `DEBUG_CHARGE_STATUS_FOR_NON_EV` (`--debug-charge-status-for-non-ev`) to
  also request the charge management data for vehicles that are not treated as
  EVs, such as the MG ZS Hybrid+ (`ZS32`) and MG3 Hybrid+ (`ZP22`), and log what
  the cloud answers. The result is not published or used. It helps find out
  whether these cars can provide fuel use (`powerUsageOfDay`) after all (#528).

* Optionally read the vehicle status SAIC has cached (`GET /vehicle/status/cache`),
  which does not wake the car. It runs on its own timer while the car is
  inactive, so SoC, range, mileage, locks and tyre pressures stay fresher
  between the daily live polls. It is off by default. Set the default interval
  with `CACHED_STATUS_INTERVAL` (seconds, 0 = off) or change it at runtime with
  `refresh/period/cachedStatus/set`, also available as a Home Assistant number.
  Implausible responses (bad odometer, SoC or range, unchanged or stale
  `statusTime`) are dropped, cached data never replaces newer live data, and it
  does not change the activity or charging state (#505, #506).

* Publish `refresh/lastStatusTime` (Home Assistant: "Last vehicle status time"),
  the time SAIC last heard from the car, from both live polls and cached reads.
  It never moves backwards (#505, #506).

* Publish `refresh/lastCachedState` (Home Assistant: "Last cached vehicle
  state"), the time the gateway last read an accepted cached status. This is a
  debug aid; `refresh/lastVehicleState` still shows live polls only (#505, #506).

* Add `DEBUG_CACHED_STATUS_IGNORE_VEHICLE_STATE` to read the cached status in
  every polling phase, including while driving or charging and with the
  refresh mode `off`, to check when the cache is updated (#505, #506).

* Add steering-wheel heating. Switch it on or off with
  `climate/steeringWheelHeating/set` (`on`/`off`). The state is published on
  `climate/steeringWheelHeating`, where any heating level above 0 counts as
  `on`, and a Home Assistant switch is added (#513).

* Support MAXUS Europe. Select an API preset with `--saic-preset`
  (`SAIC_PRESET`: `mg_eu`, `mg_au`, `mg_tr` or `maxus_eu`) and override the
  app ID sent at login with `--saic-device-app-id` (`SAIC_DEVICE_APP_ID`)
  (#508, #509).

* Add the `mg_br` API preset for MG i-SMART LATAM (Brazil), tested on an MG4
  Urban. Requires client 0.16.0 (#533).

* Open and close a power tailgate with `doors/boot/powerTailgate/set`
  (`open`/`close`), also available as a Home Assistant "Power Tailgate" cover
  that is disabled by default, except on the MG S6 EV, where it is enabled. The
  state comes from `doors/boot`. The model configuration code `CTRLBOOT` decides
  whether a car has one (`2` adds it, `0` removes it). When the code is absent,
  the series decides, and the long variant of the MG S6 EV (`MIS3E L`) has no
  power tailgate. The command is offered to every car; cars without one are
  expected to refuse it. Only tested on an MG S6 EV. `doors/boot/set` still
  only unlocks the boot (#523, #524, #534).

### Changed

* Require `saic-ismart-client-ng` 0.17.0, which allows httpx 0.29 and
  pycryptodome 4, and allow httpx 0.29 (#506, #515, #523, #533, #547, #548).

* Publish the door, boot, tyre pressure and interior temperature entities, and
  detect the sunroof, from the vehicle model configuration (`DOOR`, `BOOT`,
  `J17`, `INTEMP`, `S35`). This removes the rear door entities on 2-door cars
  such as the MG Cyberster. An entity the configuration does not declare is
  still published but disabled by default, so you can enable it, and existing
  installs keep the entities they already use. A missing configuration code
  keeps the feature (#499).

* Link the car's Home Assistant device to the gateway device, which carries the
  gateway version (#525).

* Log a one-time hint for the MG4 Urban `AH4EM` series, which is sold with 43 kWh
  and 54 kWh packs that the series cannot tell apart. The default stays 54 kWh
  except for `AH4EM L`. Set `BATTERY_CAPACITY_MAPPING` to override it (#526,
  #535).

* Run the full CI on the monthly lock file update PR, and run the updated
  dependencies with a read-only token (#503, #521).

* Remove the `inflection` dependency. The Home Assistant unique IDs stay the
  same, and `snake_case` now raises `TypeError` for a value that is not a
  string (#548).

* Refresh the lock file (paho-mqtt 2.2.0, pyyaml, anyio, certifi and others)
  (#548).

* Update certifi, coverage, ruff and tzlocal (#507).

* Update the development dependencies and the GitHub Actions (#514, #529,
  #530, #531, #532, #538).

### Fixed

* Report 77 kWh as the battery capacity of the MG S6 EV (`MIS3E`) when the car
  has an NMC pack. Before, the capacity was unknown and the gateway logged a
  warning. Set `BATTERY_CAPACITY_MAPPING` to override it (#546).

* Send one heated seat per request. Some cars, including a 2026 MG4, silently
  ignore the request that carried both front seats: the cloud answered
  `Success` but the seat stayed off. The front-left and front-right commands
  now use `control_heated_seat`, which also means they no longer overwrite the
  other seat's level.

* Stop polling at the charging interval when the charge data stops arriving.
  If the vehicle status answers but the charge management call fails for three
  polls in a row, the gateway now assumes charging has ended. Before, it kept
  the last charging interval and woke the car all day, draining the 12V battery
  (#510). `drivetrain/charging` is now also set to `false` at that moment. Before,
  the retained value stayed `true`, so the Charging switch and other MQTT clients
  still showed a charge (#519).

* Treat the MG ZS Hybrid+ (`ZS32`) as a non-EV. The gateway no longer polls
  charge data for it, which stops the `Error updating charge status` message
  every minute. Its A/C range is now 17 to 33 °C, taken from the iSmart app and
  not yet tested on a car. Battery and charging entities are published but
  disabled by default on non-EV cars (#528, #536).

* Do not send a target SoC when setting the charge current limit on cars that
  do not support one (LFP battery). The car may have rejected the command with
  "remote control instruction failed". This is not confirmed on a car yet
  (#467, #537).

* Read message times in the SAIC server's timezone instead of UTC. SAIC sends
  `messageTime` in server local time without a timezone, so
  `info/lastMessage/messageTime` and the check for new messages were off by one
  or two hours. `createTime` is
  used when present. Set the server timezone with `--saic-message-timezone`
  (`SAIC_MESSAGE_TIMEZONE`, default `Europe/Rome`). Messages without a time are
  still read, but no longer count as the newest message.

* Keep the refresh mode `off` across gateway restarts after a `force` or
  `charging_detection` command from Home Assistant. Home Assistant retains the
  command, so it replaced the retained `off` on the broker and the gateway
  started in `periodic`. The gateway now puts the previous mode back on
  `refresh/mode/set` once the one-shot refresh has started.

## 0.13.0

### Added

* Publish `drivetrain/chargingDataAvailable` (`online`/`offline`). The Battery
  Charging sensor, Remaining charging time and Charging finished entities go
  unavailable in Home Assistant after 3 consecutive failed charge status
  requests, for example when the car falls into deep sleep right after a
  charge, instead of showing a stale value. The Charging switch stays
  available (#471).

* Document the observed `chargingType` values and the availability topics in
  the README (#472, #476).

### Changed

* Replace gmqtt with aiomqtt for MQTT connectivity. The new client uses a
  pure-asyncio architecture — no more `run_coroutine_threadsafe` cross-thread
  calls. Reconnect now uses exponential backoff (5 s → 10 s → … → 5 min)
  instead of a fixed interval (#457).

* Mark a vehicle `offline` only after 3 consecutive failed polls, so a single
  "try again later" reply from the SAIC server no longer makes every entity
  unavailable in Home Assistant (#475).

* Require `saic-ismart-client-ng` 0.10.0 and close its HTTP client on shutdown
  (#479).

* Shut down gracefully on SIGTERM, so `docker stop` no longer ends in a
  SIGKILL after 10 s (#481).

* Upgrade development dependencies (ruff 0.17, mypy 2.4), bump the GitHub
  Actions and pre-commit hooks, and add Dependabot (#480).

* Build the Docker image on the Poetry 2.5.1 base image, build the Arm images
  on native Arm runners instead of QEMU, and run the tests on Python 3.15 as a
  non-blocking check (#495, #496).

### Fixed

* Exit immediately on permanent MQTT connection failures (bad credentials,
  unknown protocol version, identifier rejected, not authorised) instead of
  looping forever (#457).

* Restore MQTT subscriptions and trigger HA re-discovery on broker reconnect
  after a transient disconnect (#457).

* Suppress spurious `WARNING: Could not extract a valid SoC kWh` log on every
  poll for non-EV vehicles. The warning is preserved for EVs where the BMS
  returns invalid data (#460).

* Publish command result topics (`Success` / `Failed: …`) with `retain=False`
  so a stale result from a previous session does not persist on the broker
  across restarts (#461).

* Emit `retain` as a JSON boolean (`true`/`false`) in Home Assistant MQTT
  discovery payloads instead of the string `"true"`/`"false"` that the HA
  schema requires (#459).

* Do not publish the charging cable lock state for models that do not report
  it, such as the MG ZS EV, instead of always publishing "unlocked". The
  commanded state is published after a lock or unlock command (#477).

* List what is missing when an ABRP update is skipped, instead of always
  reporting a missing configuration (#470).

* Log SAIC API timeouts and "try again later" replies as a short warning
  without a traceback, and log failed commands on transient API errors at
  ERROR level (#473, #474).

* Fix the scheduled charging job failing with `no running event loop` since
  the aiomqtt migration, which meant the gateway never switched to `force`
  refresh at the scheduled charging start time (#484, #485).

* Exit when the MQTT connection task ends, so Docker or Kubernetes can restart
  the gateway instead of it running without MQTT. Running with MQTT disabled
  is not affected (#491).

* Do not hang at startup when the MQTT connection task crashes before the first
  connection (#489), and log such crashes instead of leaving them unreported
  (#488, #490).

* Keep references to the tasks that publish to MQTT, so they cannot be
  garbage collected before they finish, and report a clear error when
  publishing from outside the event loop (#487, #488).

* Wait up to 2 s for pending MQTT publishes on shutdown, including when the
  shutdown happens during startup, instead of dropping them (#492).

* Prefer the `RELEASE_VERSION` set at build time over the package metadata for
  the reported gateway version (#493).

* Install only the main dependency group in the Docker image (#469).

* Warn when TLS hostname verification is disabled regardless of whether a
  custom CA certificate is configured. Self-signed cert users (who typically
  have no CA file) now see the warning too (#462).

**Full Changelog**: https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/compare/0.12.0...0.13.0

## 0.12.0

### Added

* Add `--saic-user-timezone` / `SAIC_USER_TIMEZONE` config option to force
  the account timezone instead of relying on the SAIC API value. Useful when
  the API reports a wrong DST offset (#444). Discrepancies between the forced
  zone and the API value are detected by comparing the current UTC offset and
  logged at WARNING level.

* Add SoC kWh fallback for vehicles that do not report `realtimePower`: the
  gateway now estimates energy consumed from the SoC delta and battery
  capacity so the kWh sensors remain populated even without live power data
  (#448).

* Add battery capacity support for MG4 Urban (AH4EM series) (#455).

* Default MG4 Urban non-Long-Range variants to 54 kWh when no custom override
  is configured (#452).

* Home Assistant SoC icon now dynamically reflects the charging state
  (charging / discharging / idle) (#458).

### Fixed

* Persist user-set HA gateway entities across gateway restarts by retaining
  their `/set` commands on the MQTT broker (refresh mode, all four refresh
  periods, and total battery capacity). On reconnect the existing command-
  dispatch path replays the retained value before `configure_missing()` would
  apply config defaults. A retained one-shot refresh mode (`force`,
  `charging_detection`) is dropped on replay so a single-shot poll does not
  fire on every restart.

  Note: on first upgrade only entities you change *after* the upgrade become
  persistent. Existing retained STATE values on the broker are not converted
  into retained `/set` commands. (#441)

* Forward the retain flag through all typed publish methods so that retained
  state is correctly preserved on the broker across reconnects (#443).

* Republish the effective Total Battery Capacity to its state topic right after
  the user updates the HA number. The `_set` handler used to only mutate the
  in-memory override and rely on the next vehicle poll to refresh the shared
  sensor topic, leaving the HA sensor stuck on the previous (often hardcoded
  per-model default) value while the number widget already showed the new
  setting. A payload of `0` re-publishes the per-model default via
  `real_battery_capacity` (#445).

**Full Changelog**: https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/compare/0.11.0...0.12.0

## 0.11.0

### Added

* Add Python 3.14 support (#416)
* Add SoC timestamp support for openWB integration (#425)
* Add energy-based vehicle refresh for openWB integration (#426)
* Add polling phase visibility and `charging_detection` refresh mode (#430)
* Add HA Event entity for command errors (#432)
* Add HA Event entity for vehicle messages (#434)

### Fixed

* Improve HA discovery sensor configurations (#418)
* Add max-page guard to alarm message fetching loop (#420)
* Improve ABRP and OsmAnd integration error handling and cleanup (#421)
* Use `maxsplit=1` in string split operations (#422)
* Standardize on UTC-aware datetimes in `vehicle.py` (#423)
* Miscellaneous code quality and test fixes (#424)
* Reject vehicle status updates with bogus timestamps (#427)
* Skip partial mileage values that exceed total mileage (#428)
* Reset shutdown grace period when significant charging stops (#431)
* Publish window entities as `binary_sensor` instead of `switch` (#435)
* Deduplicate `pollingPhase` MQTT publishes (#436)

### Changed

* Parallelize multi-arch Docker builds with reusable workflow (#413)
* Bump all GitHub Actions to Node 24 (#414)
* Replace `pmeier/pytest-results-action` with `mikepenz/action-junit-report` (#415)
* Update dev dependencies (ruff, pytest, pylint) (#417)
* Add local setup guide and `CONTRIBUTING.md` (#429)

**Full Changelog**: https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/compare/0.10.0...0.11.0

## 0.10.0

### Added

* Publish gateway version to MQTT and HA device info
* Add origin info to HA MQTT discovery payloads
* Add gateway HA device with account diagnostics and unified login flow
* Fetch and publish user timezone from SAIC API
* Add post-login callbacks to ReloginHandler for immediate relogin on API logout
* Add MG Cyberster (EC32) battery capacity
* Add support for configurable total battery capacity via MQTT commands
* Read environment variables from `.env` file if present by @bj00rn in #366
* Add option to skip hostname check when using custom TLS certificate by @bj00rn in #362
* Allow use of TLS without custom/self-signed certificate chain by @bj00rn in #349
* Connect early to MQTT to allow dumping of the initial login process
* Enable deferred MQTT command handling
* Print version on start-up and add container image labels by @tosate in #372
* Add VS Code devcontainer configuration by @bj00rn in #358
* Set non-root user in Dockerfile by @nanomad in #351
* Added docker compose commands to README by @CubieMedia in #341

### Fixed

* Correct battery heating and scheduled charging timezone handling (#395, #157)
* Preserve meaningful stop reasons for battery heating and charging (#396)
* Republish command entity states after broker/HA restart
* Filter unsupported SoC options for vehicles without target SoC (#399)
* Handle PHEV ignore codes for target SoC and scheduled charging
* Improve relogin strategy and fix race conditions (#386)
* Update HA auto-discovery config and remove deprecated `object_id` from HA MQTT discovery payloads (#376) by @Troon in #377
* Fall back to `RELEASE_VERSION` env var for gateway version in Docker
* Fix OpenWB logging error due to type mismatch by @zusorio in #374
* Fix broken helptext interpolation by @bj00rn in #361
* Clear some retained messages after processing them
* OsmAnd: Default to knots as a unit of measure

### Changed

* Rework help output with argument groups by @bj00rn in #363
* Extract and refactor command handlers using strategy pattern
* Extract MqttCommandHandler and OpenWB integration into separate modules
* Major internal refactoring of HA discovery messages and VehicleDataPublisher
* Upgrade saic-ismart-client-ng to 0.9.2
* Drop pylint in favor of ruff and mypy
* Update README.md for Türkiye API and region code information by @nirnaeth-arnoediad in #409

### New Contributors

* @CubieMedia made their first contribution in #341
* @bj00rn made their first contribution in #349
* @zusorio made their first contribution in #374
* @Troon made their first contribution in #377
* @nirnaeth-arnoediad made their first contribution in #409

## 0.9.8

### What's Changed
*  VehicleInfo: Use case-insensitive property codes

## 0.9.7

### What's Changed
*  Expose "Total Battery Capacity" in HA

## 0.9.6

### What's Changed
*  Simplify battery capacity decoding

## 0.9.5

### What's Changed
* Extend ZS EV battery capacity to high trim and long range models by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/339

## 0.9.4

### What's Changed
* Introduce armv7 support instead of armv6 by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/336

## 0.9.3

### What's Changed
* Restore phone login by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/334

## 0.9.2

### What's Changed
* Migrated Last Charge SoC kWh sensor to 'measurement' state_class

## 0.9.1

### What's Changed
* Fixed a bug in message processing when no messages where found on SAIC servers

## 0.9.0 

### What's Changed
* Compatibiltity with the latest mobile app release
* #292: Push HA discovery again when HA connects to broker by @krombel in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/294
* add random delay before pushing discovery by @krombel in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/295
* #296: Detect charging from BMS instead of car state by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/298
* Mark 'Last Charge SoC kWh' in HA as a TOTAL_INCRESING sensor so that it can be used in Energy Dashboard by @nanomad
* Expose journey ID to Home Assistant by @nanomad
* Internally mark the car as "shutdown" only after the car state changes.
This avoids looking for a "charging started" event as soon as the charging is completed by @nanomad
* Keep retrying initial login by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/319
* Publish window status only if mileage is reported properly by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/320

### New Contributors
* @krombel made their first contribution in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/294

**Full Changelog**: https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/compare/0.7.1...0.9.0

## 0.7.1

### What's changed
* #287: Gracefully handle cases where the messages api returns no data by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/290

## 0.7.0

## What's Changed
* Fixed many stability issues with the login process
* Fixed battery capacity calculation for newer MG4 variants
* Updated README.md with SAIC API Endpoints section by @karter16 in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/260
* Add suffix to battery heating stop reason topic to allow discriminate it from battery heating topic by @pakozm in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/253
* Gracefully handle scenarios where we don't know the real battery capcity of the car by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/261
* Initial support for fossil fuel cars like MG3 Hybrid by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/262
* Move relogin logic to the MQTT Gateway instead of the API library by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/265
* [WIP] Expose Find by car functionality by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/266
* Fix #73: Allow running the gateway without an MQTT connection by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/267
* Minor updates by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/268
* #283: Publish HA discovery once per car by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/284
* #279: Restore the original normalization rule by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/285

## New Contributors
* @karter16 made their first contribution in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/260
* @pakozm made their first contribution in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/253

**Full Changelog**: https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/compare/0.6.3...0.7.0

## 0.6.3

### What's changed

* Feat: try to recover SoC% from vehicle state if BMS is not responding by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/247
* Fix tests for drivetrain soc from vehicle state by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/248

## 0.6.2

### Fixed

* Fix charge_status.bmsPackCrntV check for ABRP integration by @nanomad in #234
* Handle unreliable 3d fix information, fall back to reported altitude by @nanomad in #235
* Make message handling more robust by @nanomad in #237
* Process MQTT messages after we receivied a list of cars by @nanomad in #238
* ABRP-1537: Drop future timestamps when pushing data to ABRP by @nanomad in #242

### What's changed

* Try to extract remaining electric range from either car or BMS by @nanomad in #236

## 0.6.1

### Fixed

* Charging power and current showing 0 on models different from MG4
* HA: Heading sensor is now recorded with a unit of measure

### What's Changed

* HA: Allow overriding the default "Unavailable" behaviour via HA_SHOW_UNAVAILABLE by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/220
* mplement missing hash function for HaCustomAvailabilityEntry by @nanomad in #222
* Add IGNORE_BMS_CURRENT_VALIDATION and decode API responses by @nanomad in #225
* Drop IGNORE_BMS_CURRENT_VALIDATION experiment, just mark current as invalid if bmsPackCrntV is 1 (None or 0 means valid) by @nanomad in #226
* Add Unit of measure to heading sensor. by @nanomad in #228

## 0.6.0

### Import upgrade notes

Please note that 0.6.0 will more aggresively mark the vehicle as offline on Home Assitant in order to avoid providing false
information to the user. When the vehicle is "offline" no commands can be sent to it, except for a force refresh.

### Added

* Support for openWB software version 2.0 by @tosate in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/172
* Expose power usage stats by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/178
* Added support for cable lock and unlock by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/188
* Exponential backoff during polling failures by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/193
* Expose last charge start and end times by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/201
* Add sensors for current journey and OBC data by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/205
* Side lights detection by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/210

### Fixed

* Battery capacity for MG ZS EV Standard 2021 by @tosate in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/160
* Add battery capacity for MG5 Maximum Range Luxury by @sfudeus in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/166
* Fix initial remote ac temp value by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/175
* Apply battery_capacity_correction_factor to lastChargeEndingPower by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/176
* Detect DRIVETRAIN_HV_BATTERY_ACTIVE when rear window heater is on by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/177
* Read electric estimated range from BMS and Car State as it gets reset during parking by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/181
* Compute charging refresh period based on charging power.  by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/183
* Re-introduce tests and run them every push by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/189
* Run CI on push and PR by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/190
* Mark car not available if polling fails by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/191
* Temporary fix: require just a vehicle state refresh to mark vehicle loop as completed by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/192
* Assume speed is 0.0 if we have no GPS data by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/196
* Fix Charging finished sensor by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/197
* Do not send invalid data to ABRP and MQTT by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/199
* Fix test data by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/200
* Data validation by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/204
* During charging, do not easily fall back on the active refresh period by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/206
* Fix BMS and Journey sensors by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/207
* Fix currentJourneyDistance scale factor by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/208
* GPS and Charging detection fixes by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/209
* Remove special characters from MQTT topics. by @tosate in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/214
* Avoid processing vehicle status updates if the server clock has drifted too much by @nanomad in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/211

### New Contributors
* @tosate made their first contribution in https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/pull/160

**Full Changelog**: https://github.com/SAIC-iSmart-API/saic-python-mqtt-gateway/compare/0.5.15...0.6.0

## 0.5.15

### Added

* Battery capacity for MG4 Trophy Extended Range
* Battery capacity for MG5 SR Comfort

## 0.5.10

### Added

* MQTT: Add support for scheduled battery heating. Payload is JSON with startTime and mode (on or off)
* HA: Expose scheduled battery heating
* HA: Expose some switches as sensors as well to ease automations

## 0.5.9

### Added

* MQTT: Add support for battery heating. True means ON, False means OFF
* HA: Expose battery heating as an ON-OFF switch

## 0.5.8

### Added

* MQTT: Add support for heated seats control on both front left and front right seats. Values range from 0-3 on some
  models, 0-1 on others. 0 means OFF
* HA: Expose heated seats control as either a select with 4 states (OFF, LOW, MEDIUM, HIGH) or as a ON-OFF switch
  depending on the reported car feature set

## 0.5.7

### Fixed

* Align some vehicle control commands to their actual behavior on the official app
* Door closing command should be more reliable now

### Added

* The new option `SAIC_PHONE_COUNTRY_CODE` can be used to specify the country code for the phone number used to login

## 0.5.2

### Fixed

* Gateway was not logging-in properly after a logout

### Changed

* Config option `SAIC_REST_URI` now points to the new production API endpoint by default

### Added

* Config option `SAIC_REGION` is used to select the new API region
* Config option `SAIC_TENANT_ID` is used to select the new API tenant

Both values default to the EU instance production values

### Removed

* Drop config option `SAIC_URI` as it is no longer relevant

## 0.5.1

### Fixed

* Typo in check_for_new_messages() fixed

### Added

* Configurable messages-request-interval

## 0.5.0

### Changed

* Switch to saic-python-client-ng library (New SAIC API)
* blowing only command fixed

## 0.4.7

### Changed

* Whenever a chargingValue is received that is different from the last received value, a forced refresh is performed
* The socTopic is an optional field in the charging station configuration

## 0.4.6

### Fixed

* Detection of battery type
* Remove special characters from username to generate valid MQTT topics
* Setting ha_discovery_enabled to False had no effect
* Docker image based on python:3.11-slim
* Force refresh by charging station only if charging value has changed
* MQTT connection error logging
* Front window heating enables "Blowing only"

## 0.4.5

### Fixed

* Binary string decoding issue fixed in saic-python-client 1.6.5

## 0.4.4

### Fixed

* Error message decoding issue fixed in saic-python-client 1.6.4

## 0.4.3

### Fixed

* Previous fix corrects dispatcher message size for V2 messages. Now it is also fixed for V1 messages.

## 0.4.2

### Fixed

* Previous fix works only for messages without application data. Those are typically error messages that are provided
  with wrong dispatcher message size

## 0.4.1

### Fixed

* Calculate dispatcher message size and use the calculated value if it differs from the provided API value

## 0.4.0

### Added

* Control charge current limit
* Dynamic refresh period during charging
* Force polling around scheduled charging start
* Further A/C enhancements
* Generic charging station integration (OPENWB_LP_MAP argument is deprecated now)
* TLS support

## 0.3.0

### Added

* Keep polling for a configurable amount of time after the vehicle has been shutdown
* Battery (SoC) target load
* Start/Stop charging
* Enhanced A/C control
* Turn off message requests when refresh mode is off
* Home Assistant auto-discovery

### Fixed

* Vehicle and charging status updates stop after a while
* Inconsistent topic name for battery management data (BMS) removed

## 0.2.4

### Added

* docker support for architecture linux/arm/v7

## 0.2.3

### Added

* Using new saic-ismart-client (version 1.3.0)
* Feature: transmit ABRP data even if we have no GPS data

### Fixed

* empty environment variables are ignored
* Driving detection fixed

## 0.2.2

Vehicle control commands are finally working

### Added

* Turn front window defroster heating on or off
* Turn A/C on or off
* Configurable re-login delay
* Using new saic-ismart-client (version 1.2.6)
* Environment variable to configure log level

### Fixed

* environment variable overwrites the predefined default value

## 0.2.1

### Added

* MQTT commands documented in README.md

### Changed

* Wait 15 seconds (average SMS delivery time) for the vehicle to wake up
* Using new saic-ismart-client (version 1.1.7)
* Improved parsing for configuration value mappings

### Fixed

* Make force command more reliable
