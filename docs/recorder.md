# Keeping the Home Assistant database small

This integration adds one sensor. Only its state (`Buy`, `Sell`, `Save`, `Consume` or `Stop`) goes into the database, at most about 100 small rows per day. If your database is growing fast, the cause is usually a sensor that updates every few seconds. This page helps you find it and clean up safely.

The facts below were checked against Home Assistant 2026.2.3.

## 1. Find out what fills the database

Run these queries on a **copy** of the database, for example the one inside a Home Assistant backup, so they cannot slow down or damage the live one. They only read, and work on SQLite, MariaDB/MySQL and PostgreSQL.

For SQLite, with the copy in the current folder:

```bash
sqlite3 -readonly home-assistant_v2.db
```

**Rows per entity over the last 24 hours**

```sql
SELECT m.entity_id, COUNT(*) AS state_rows
FROM states s
JOIN states_meta m ON m.metadata_id = s.metadata_id
WHERE s.last_updated_ts > (SELECT MAX(last_updated_ts) FROM states) - 86400
GROUP BY m.entity_id
ORDER BY state_rows DESC
LIMIT 25;
```

A sensor that updates every 5 seconds shows up with about 17,000 rows.

**Attribute data per entity over the last 24 hours**

```sql
SELECT u.entity_id,
       COUNT(*) AS attribute_rows,
       SUM(LENGTH(a.shared_attrs)) AS attribute_size
FROM (
    SELECT DISTINCT m.entity_id, s.attributes_id
    FROM states s
    JOIN states_meta m ON m.metadata_id = s.metadata_id
    WHERE s.last_updated_ts > (SELECT MAX(last_updated_ts) FROM states) - 86400
) u
JOIN state_attributes a ON a.attributes_id = u.attributes_id
GROUP BY u.entity_id
ORDER BY attribute_size DESC
LIMIT 25;
```

Identical attributes are stored once, so many `attribute_rows` means the attributes themselves keep changing. The size is in characters on SQLite and PostgreSQL and in bytes on MariaDB/MySQL.

**Events over the last 24 hours**

```sql
SELECT t.event_type, COUNT(*) AS event_rows
FROM events e
JOIN event_types t ON t.event_type_id = e.event_type_id
WHERE e.time_fired_ts > (SELECT MAX(time_fired_ts) FROM events) - 86400
GROUP BY t.event_type
ORDER BY event_rows DESC
LIMIT 25;
```

**Long-term statistics per sensor**

```sql
SELECT m.statistic_id, COUNT(*) AS hourly_rows
FROM statistics s
JOIN statistics_meta m ON m.id = s.metadata_id
GROUP BY m.statistic_id
ORDER BY hourly_rows DESC
LIMIT 25;
```

This is normally at most 24 rows per sensor per day. These rows are never purged.

Also search the Home Assistant log for `exceed maximum size of 16384 bytes`. It names entities whose attributes are too large to be stored.

## 2. Configure the recorder

Replace the example entities with what you found in step 1.

```yaml
# configuration.yaml
recorder:
  purge_keep_days: 7      # default 10
  commit_interval: 30     # default 5 seconds
  db_max_retries: 10      # default
  db_retry_wait: 3        # default, in seconds
  exclude:
    domains:
      - update
    entity_globs:
      - sensor.*_rssi
      - sensor.*_linkquality
      - sensor.*_uptime
    entities:
      - sensor.example_inverter_grid_frequency
```

- **Excluding an entity also stops its long-term statistics.** Do not exclude sensors used by the Energy dashboard or in statistics graphs. For a chatty sensor you want to keep, lower the update rate at the source instead.
- **The filter works on whole entities only.** It cannot leave out a single attribute; only the integration can do that.
- **Be careful when you add `include`.** With `include: entities:`, only those entities are rescued from `exclude`. As soon as you add `include: domains:` or `include: entity_globs:`, everything that is not included is no longer recorded.
- **`purge_keep_days`** covers detailed history and 5-minute statistics. Hourly statistics are kept forever, so 5 to 10 days is enough for most homes.
- **`commit_interval`** groups writes, which spares an SD card. It does not reduce the number of rows, and a crash loses up to that many seconds of history.
- **`db_max_retries` and `db_retry_wait`** help when the database is briefly unreachable. They do not reduce writes.

Check the configuration under **Developer tools → YAML**, then restart Home Assistant.

## 3. Clean up

1. **Make a backup** under **Settings → System → Backups** and check that it includes the database. MariaDB and PostgreSQL servers outside Home Assistant need their own dump (`mariadb-dump` or `pg_dump`).
2. **Check free disk space.** Keep at least twice the size of the database free.
3. **Remove the history of the entities you excluded.** This cannot be undone. Without `keep_days`, all their detailed history goes; existing long-term statistics stay.

   ```yaml
   action: recorder.purge_entities
   data:
     entity_globs:
       - sensor.*_rssi
     entity_id:
       - sensor.example_inverter_grid_frequency
   ```

4. **Wait until it is done**, then give the space back to the disk at a quiet moment:

   ```yaml
   action: recorder.purge
   data:
     keep_days: 7
     repack: true
   ```

5. Run the queries from step 1 again a day later.

What to expect from `repack: true`:

| Database | What runs | Impact |
| :--- | :--- | :--- |
| SQLite | `VACUUM` | Rewrites the whole file. Needs free space up to about twice the file size, and blocks other writes. |
| MariaDB/MySQL | `OPTIMIZE TABLE` | Usually rebuilds every table. Needs free space for a copy of the largest table. |
| PostgreSQL | `VACUUM` | Does not block normal use, but makes space reusable without shrinking the files much. Only a manual `VACUUM FULL` shrinks them, and that locks each table. |

New history waits in memory while the repack runs, and history graphs may be slow or incomplete. Automations keep working. Do not restart Home Assistant or cut the power in the meantime. On a Raspberry Pi with a database of several GB it can take a long time.

Home Assistant already purges every night and repacks once a month by default, so this is normally a one-time job.

## 4. What changed in 2027.1.0

For automations, also see [Upgrading to 2027.1.0](../README.md#-upgrading-to-202710) in the README.

| Change | What to do |
| :--- | :--- |
| Attributes are no longer stored in the database (only the name is) | Dashboards, templates and automations that read the **current** attributes keep working. Graphs of an attribute's history stay empty; use a template sensor (below). |
| `current_price_bonus` and `current_solar_bonus_price` are removed; they were always `0` | Use `price_bonus_eur_kwh` of the current slot in `schedule`. |
| New action `zonneplan_peakdetect.get_schedule` | Optional: use it in scripts instead of the `schedule` attribute. |
| The action is recalculated when the forecast changes and on every quarter hour, no longer every 30 seconds | Nothing. A yearly export sensor that reaches its limit is noticed within 15 minutes. |
| Without a usable forecast the sensor goes to `Stop`, where it used to keep its last action | Check automations that do something on `Stop`. |
| Diagnostics can be downloaded from the integration's page | Attach them to a bug report. |

**Keep the history of one value**

```yaml
template:
  - sensor:
      - name: Battery price multiplier
        state: "{{ state_attr('sensor.battery_optimizer_action', 'current_price_multiplier') }}"
        availability: "{{ has_value('sensor.battery_optimizer_action') }}"
        state_class: measurement
```

**Replace a removed attribute**

```yaml
template:
  - sensor:
      - name: Current solar bonus
        unit_of_measurement: "€/kWh"
        state: >
          {% set slots = state_attr('sensor.battery_optimizer_action', 'schedule') or [] %}
          {% set ns = namespace(bonus=0) %}
          {% for slot in slots if slot.datetime | as_datetime <= now() %}
            {% set ns.bonus = slot.price_bonus_eur_kwh %}
          {% endfor %}
          {{ ns.bonus }}
```

**Find the next `Buy` slot in a script**

```yaml
sequence:
  - action: zonneplan_peakdetect.get_schedule
    target:
      entity_id: sensor.battery_optimizer_action
    response_variable: result
  - variables:
      next_buy: >
        {{ result['sensor.battery_optimizer_action'].schedule
           | selectattr('action', 'eq', 'Buy')
           | map(attribute='datetime')
           | map('as_datetime')
           | select('gt', now())
           | first | default('none') }}
```

**Trigger only when the action changes**

A state trigger without `to` also fires when only an attribute changes, which is up to every 15 minutes. Add `to: null`:

```yaml
triggers:
  - trigger: state
    entity_id: sensor.battery_optimizer_action
    to: null
```
