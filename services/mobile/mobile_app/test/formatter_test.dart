import 'package:flutter_test/flutter_test.dart';
import 'package:health/health.dart';
import 'package:timezone/data/latest.dart' as tzdata;
import 'package:timezone/timezone.dart' as tz;

import 'package:charite_wearables/health_data_formatter.dart';

HealthDataPoint _point(HealthDataType type, HealthValue value) {
  final t = DateTime(2026, 1, 1, 8);
  return HealthDataPoint(
    uuid: 'x',
    value: value,
    type: type,
    unit: HealthDataUnit.COUNT,
    dateFrom: t,
    dateTo: t.add(const Duration(minutes: 1)),
    sourcePlatform: HealthPlatformType.appleHealth,
    sourceDeviceId: 'd',
    sourceId: 's',
    sourceName: 'n',
  );
}

void main() {
  test('Android basal rate is separate from Apple resting energy', () {
    final apple = _point(
      HealthDataType.BASAL_ENERGY_BURNED,
      NumericHealthValue(numericValue: 1800),
    );
    apple.unit = HealthDataUnit.KILOCALORIE;
    final android = HealthDataPoint(
      uuid: apple.uuid,
      value: apple.value,
      type: apple.type,
      unit: apple.unit,
      dateFrom: apple.dateFrom,
      dateTo: apple.dateTo,
      sourcePlatform: HealthPlatformType.googleHealthConnect,
      sourceDeviceId: apple.sourceDeviceId,
      sourceId: apple.sourceId,
      sourceName: apple.sourceName,
    );
    final formatted = formatHealthDataByType([apple, android]);
    expect(
      (formatted['cumulative'] as List).single['type'],
      'BASAL_ENERGY_BURNED',
    );
    expect(
      (formatted['instantaneous'] as List).single['type'],
      'BASAL_METABOLIC_RATE',
    );
    expect(
      (formatted['instantaneous'] as List).single['unit'],
      'KILOCALORIE_PER_DAY',
    );
    expect(categoryForPoint(android), 'instantaneous');
  });

  test('duration retains fractional minutes and labels the computed unit', () {
    final original = _point(
      HealthDataType.SLEEP_LIGHT,
      NumericHealthValue(numericValue: 1),
    );
    original.dateTo = original.dateFrom.add(
      const Duration(seconds: 90, milliseconds: 250),
    );
    final formatted =
        (formatHealthDataByType([original])['duration'] as List).single;
    expect(formatted['value'], closeTo(90.25 / 60, 1e-12));
    expect(formatted['durationMinutes'], closeTo(90.25 / 60, 1e-12));
    expect(formatted['unit'], 'MINUTE');
  });

  test(
    'all categories preserve instants, endpoints and microseconds across DST and travel',
    () {
      tzdata.initializeTimeZones();
      final instants = [
        '2026-11-03T10:00:00.123456+01:00',
        '2026-07-03T10:00:00.123456+02:00',
        '2026-10-25T02:30:00.123456+02:00',
        '2026-10-25T02:30:00.123456+01:00',
        '2026-03-29T01:59:59.123456+01:00',
        '2026-03-29T03:00:00.123456+02:00',
      ];
      for (final zone in ['UTC', 'Europe/Berlin', 'America/New_York']) {
        for (final text in instants) {
          final instant = DateTime.parse(text);
          final start = tz.TZDateTime.from(instant, tz.getLocation(zone));
          final end = start.add(const Duration(seconds: 90, microseconds: 123));
          for (final type in [
            HealthDataType.HEART_RATE,
            HealthDataType.STEPS,
            HealthDataType.SLEEP_DEEP,
          ]) {
            final original = _point(type, NumericHealthValue(numericValue: 61));
            final point = HealthDataPoint(
              uuid: original.uuid,
              value: original.value,
              type: type,
              unit: original.unit,
              dateFrom: start,
              dateTo: end,
              sourcePlatform: original.sourcePlatform,
              sourceDeviceId: original.sourceDeviceId,
              sourceId: original.sourceId,
              sourceName: original.sourceName,
            );
            final category = categorizeHealthDataType(type);
            final formatted =
                (formatHealthDataByType([point])[category] as List).single
                    as Map;
            final startKey = category == 'instantaneous'
                ? 'timestamp'
                : category == 'cumulative'
                ? 'periodStart'
                : 'startTime';
            expect(formatted[startKey], instant.toUtc().toIso8601String());
            if (category != 'instantaneous') {
              final endKey = category == 'cumulative' ? 'periodEnd' : 'endTime';
              expect(formatted[endKey], end.toUtc().toIso8601String());
            }
          }
        }
      }
    },
  );

  test('only finite numeric values reach the upload payload', () {
    final formatted = formatHealthDataByType([
      _point(HealthDataType.HEART_RATE, NumericHealthValue(numericValue: 61)),
      _point(
        HealthDataType.AUDIOGRAM,
        AudiogramHealthValue(
          frequencies: [1000],
          leftEarSensitivities: [20],
          rightEarSensitivities: [25],
        ),
      ),
    ]);
    final values = [
      for (final list in formatted.values)
        for (final point in list as List) point['value'],
    ];
    expect(values, [61]);
  });

  test('local offset follows the zone and stays unknown for plain UTC', () {
    tzdata.initializeTimeZones();
    final summer = DateTime.utc(2026, 7, 3, 8);
    final winter = DateTime.utc(2026, 12, 3, 8);
    String? at(DateTime t, String zone) =>
        localUtcOffset(tz.TZDateTime.from(t, tz.getLocation(zone)));
    expect(at(summer, 'Europe/Berlin'), '+02:00');
    expect(at(winter, 'Europe/Berlin'), '+01:00');
    expect(at(winter, 'America/St_Johns'), '-03:30');
    expect(at(summer, 'Asia/Kolkata'), '+05:30');
    expect(localUtcOffset(summer), isNull);

    final point = _point(
      HealthDataType.HEART_RATE,
      NumericHealthValue(numericValue: 60),
    );
    point.dateFrom = tz.TZDateTime.from(summer, tz.getLocation('Europe/Berlin'));
    final reading =
        (formatHealthDataByType([point])['instantaneous'] as List).single;
    expect(reading['timestamp'], '2026-07-03T08:00:00.000Z');
    expect(reading['localUtcOffset'], '+02:00');
  });
}
