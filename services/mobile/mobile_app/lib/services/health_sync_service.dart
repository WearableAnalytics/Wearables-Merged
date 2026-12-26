import 'dart:async';
import 'dart:io';

import 'package:device_info_plus/device_info_plus.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:health/health.dart';

import '../health_data_types.dart';
import '../storage_service.dart';
import 'device_lock_service.dart';
import 'health_upload.dart';
import 'sync_activity_notifier.dart';

enum HealthSyncStatus {
  success,
  partialSuccess,
  nothingToSend,
  permissionDenied,
  protectedDataUnavailable,

  /// The personal code expired; the QR code must be rescanned
  codeExpired,

  /// The personal code was rejected by the server (e.g. 401)
  codeRejected,
  failed,
}

class HealthSyncResult {
  const HealthSyncResult({
    required this.status,
    required this.totalSent,
    required this.totalAvailable,
    required this.rangeStart,
    required this.rangeEnd,
    this.lastError,
  });

  final HealthSyncStatus status;
  final int totalSent;
  final int totalAvailable;
  final DateTime rangeStart;
  final DateTime rangeEnd;
  final String? lastError;

  bool get hasUploads => totalSent > 0;
  bool get isSuccess => status == HealthSyncStatus.success;
}

/// Handles querying the Health API, chunking the payload, and pushing it
/// to the ingest endpoint. UI/background layers simply react to the result.
class HealthSyncService {
  HealthSyncService({Health? health, Uri? endpoint})
    : _health = health ?? Health(),
      _endpoint =
          endpoint ??
          Uri.parse(
            const String.fromEnvironment(
              'INGEST_URL',
              defaultValue: 'https://wearables.charite.de/import/ingest',
            ),
          );

  final Health _health;
  final Uri _endpoint;
  // HealthKit types are read in parallel groups of this size; the plugin
  // itself queries one type after another.
  static const _typeGroupSize = 8;

  /// Resolves the target ingest endpoint
  /// In [kDebugMode], a study code may specify a custom URL for local testing; Release builds always use production [_endpoint]
  Uri endpointFor(String deviceId) {
    if (kDebugMode) {
      final custom = StorageService.codeEndpoint(deviceId);
      if (custom != null) {
        final parsed = Uri.tryParse(custom);
        if (parsed != null) return parsed;
      }
    }
    return _endpoint;
  }

  Future<HealthSyncResult> sendSinceLastSync({
    bool requestPermissions = true,
  }) async {
    final now = DateTime.now();
    final activity = SyncActivityNotifier.startSync();
    HealthSyncResult complete(HealthSyncResult result) {
      SyncActivityNotifier.reportResult(_mapOutcome(result.status));
      return result;
    }

    // One client for the whole sync, so chunks reuse the TLS connection.
    final client = HttpClient()
      ..connectionTimeout = const Duration(seconds: 30)
      ..idleTimeout = const Duration(seconds: 60);

    try {
      try {
        await _health.configure();
      } catch (e) {
        return complete(
          HealthSyncResult(
            status: HealthSyncStatus.failed,
            totalSent: 0,
            totalAvailable: 0,
            rangeStart: now,
            rangeEnd: now,
            lastError: 'Unable to configure health plugin: $e',
          ),
        );
      }

      // Use platform-specific health data types
      final types = Platform.isIOS
          ? iosHealthDataTypes
          : androidHealthDataTypes;
      final permissionTypes = Platform.isIOS
          ? iosHealthDataTypes
          : androidHealthPermissionTypes;
      if (await StorageService.isLinkedCodeRejected()) {
        return complete(_codeRejected(now, now, 0, 0));
      }
      if (await StorageService.isLinkedCodeExpired()) {
        return complete(_codeExpired(now, now, 0, 0));
      }

      final permissions = permissionsFor(permissionTypes);
      // iOS never reveals whether read access was granted (always null), so
      // only an explicit "no" counts as missing; HealthKit simply returns no
      // data for types the user declined. Treating null as denied made every
      // background wake-up report missing access.
      final hasAccess = await _health.hasPermissions(
        permissionTypes,
        permissions: permissions,
      );
      if (hasAccess != true) {
        if (!requestPermissions && hasAccess == false) {
          return complete(
            HealthSyncResult(
              status: HealthSyncStatus.permissionDenied,
              totalSent: 0,
              totalAvailable: 0,
              rangeStart: now,
              rangeEnd: now,
              lastError: 'Health permissions not granted',
            ),
          );
        }

        final granted =
            !requestPermissions ||
            await _health.requestAuthorization(
              permissionTypes,
              permissions: permissions,
            );
        if (!granted) {
          return complete(
            HealthSyncResult(
              status: HealthSyncStatus.permissionDenied,
              totalSent: 0,
              totalAvailable: 0,
              rangeStart: now,
              rangeEnd: now,
              lastError: 'Authorization not granted',
            ),
          );
        }
      }
      if (requestPermissions && Platform.isAndroid) {
        await _requestAndroidExtraAccess();
      }

      final unlocked = await DeviceLockService.isDeviceUnlocked();
      if (!unlocked) {
        return complete(
          HealthSyncResult(
            status: HealthSyncStatus.protectedDataUnavailable,
            totalSent: 0,
            totalAvailable: 0,
            rangeStart: now,
            rangeEnd: now,
            lastError:
                'Protected health data is locked. Unlock the device to sync.',
          ),
        );
      }

      final deviceId = await StorageService.getOrCreateDeviceId();
      final collectorId = await StorageService.getOrCreateCollectorId();
      final targetEndpoint = endpointFor(deviceId);
      if (kDebugMode && targetEndpoint != _endpoint) {
        debugPrint('Syncing to custom dev endpoint: $targetEndpoint');
      }
      final uploader = HealthUploader(client: client, endpoint: targetEndpoint);
      final lastSendTime = await StorageService.getLastDataSendTime();
      final initialStart = await StorageService.getInitialSyncStart();
      // On iOS, overlap by 6h so delayed Apple sync -> HealthKit writes are not skipped when they arrive after the previous sync checkpoint
      // TODO: Replace with incremental HealthKit change tracking once supported by the `health` package on iOS (or via native Swift HKAnchoredObjectQuery).
      const iosDelayedSyncLookback = Duration(hours: 6);
      final rawFrom = lastSendTime != null
          ? (Platform.isIOS
              ? lastSendTime.subtract(iosDelayedSyncLookback)
              : lastSendTime)
          : initialStart;
      final from = rawFrom.isBefore(initialStart) ? initialStart : rawFrom;

      final midnight = DateTime(now.year, now.month, now.day);
      String? lastError;
      int? steps;
      try {
        steps = await _health.getTotalStepsInInterval(midnight, now);
      } catch (e) {
        if (_isProtectedDataError(e)) {
          return complete(_locked(from, now, 0, 0));
        }
        lastError = 'Failed to read step count: $e';
      }

      int totalSent = 0;
      int totalAvailable = 0;
      SyncActivityNotifier.reportProgress(0);
      final fallbackDeviceModel = await _resolvePhoneModel();

      // On Android, prefer Health Connect's native incremental Changes API so delayed writes from third-party apps are captured regardless of timestamp
      if (Platform.isAndroid && lastSendTime != null) {
        final storedToken = await StorageService.getHealthConnectChangesToken();
        if (storedToken != null) {
          var currentToken = storedToken;
          var tokenExpired = false;
          var hasMore = true;

          while (hasMore) {
            if (!await DeviceLockService.isDeviceUnlocked()) {
              return complete(_locked(from, now, totalSent, totalAvailable));
            }
            HealthChangesResponse? response;
            try {
              response = await _health.getChanges(changesToken: currentToken);
            } catch (e) {
              if (_isProtectedDataError(e)) {
                return complete(_locked(from, now, totalSent, totalAvailable));
              }
              lastError = 'Failed to read Health Connect changes: $e';
              break;
            }
            if (response == null || response.changesTokenExpired) {
              tokenExpired = true;
              await StorageService.clearHealthConnectChangesToken();
              break;
            }

            final upserted = _health.removeDuplicates(response.upsertedDataPoints);
            totalAvailable += upserted.length;
            final nextToken = response.nextChangesToken.isNotEmpty
                ? response.nextChangesToken
                : currentToken;

            if (upserted.isNotEmpty) {
              try {
                final uploads = prepareHealthUploads(
                  points: upserted,
                  collectorId: collectorId,
                  platform: 'Android',
                  from: from,
                  to: now,
                  lastSendTime: lastSendTime,
                  stepsToday: steps,
                  fallbackDeviceModel: fallbackDeviceModel,
                );
                final serialized = uploads.fold<int>(
                  0,
                  (n, upload) => n + upload.readingCount,
                );
                if (serialized < upserted.length) {
                  lastError =
                      '${upserted.length - serialized} readings in incremental sync '
                      'could not be serialized and were skipped.';
                }
                await deliverHealthUploads(
                  uploads: uploads,
                  send: (upload) => uploader.send(upload, deviceId),
                  saveReceipt: (receipt) =>
                      StorageService.saveUploadReceipt(deviceId, receipt.document),
                  onAccepted: (count) => totalSent += count,
                  checkpoint: () =>
                      StorageService.setHealthConnectChangesToken(nextToken),
                );
              } catch (e) {
                if (e is UploadHttpException && e.statusCode == 401) {
                  await StorageService.markCodeRejected(deviceId);
                  return complete(
                    _codeRejected(from, now, totalSent, totalAvailable),
                  );
                }
                lastError = 'Upload failed: $e';
                break;
              }
            } else {
              await StorageService.setHealthConnectChangesToken(nextToken);
            }

            currentToken = nextToken;
            hasMore = response.hasMore && response.nextChangesToken.isNotEmpty;
          }

          if (!tokenExpired) {
            if (lastError == null) {
              await StorageService.updateLastDataSendTime(now);
            }
            SyncActivityNotifier.reportProgress(1);
            if (totalAvailable == 0 && lastError == null) {
              return complete(
                HealthSyncResult(
                  status: HealthSyncStatus.nothingToSend,
                  totalSent: 0,
                  totalAvailable: 0,
                  rangeStart: from,
                  rangeEnd: now,
                ),
              );
            }
            return complete(
              HealthSyncResult(
                status: _determineStatus(totalSent, totalAvailable, lastError),
                totalSent: totalSent,
                totalAvailable: totalAvailable,
                rangeStart: from,
                rangeEnd: now,
                lastError: lastError,
              ),
            );
          }
        }
      }

      // Health Connect changes token BEFORE the day-window backfill so any records written during the backfill are picked up on the next sync
      String? freshChangesToken;
      if (Platform.isAndroid) {
        try {
          freshChangesToken = await _health.getChangesToken(types: types);
        } catch (e) {
          debugPrint('Unable to mint Health Connect changes token: $e');
        }
      }

      // Work through the range one day at a time and store progress after
      // each day, so an interrupted sync resumes where it stopped instead of
      // re-sending everything (and a failed batch is retried, not skipped).
      final totalSeconds = now.difference(from).inSeconds.clamp(1, 1 << 31);

      // The next day is read from HealthKit while the current one uploads,
      // so reading and uploading overlap instead of taking turns.
      final windows = _dayWindows(from, now);
      Future<_DayRead>? nextRead = windows.isEmpty
          ? null
          : _readDay(windows.first.$1, windows.first.$2, types);

      for (var i = 0; i < windows.length; i++) {
        final (start, end) = windows[i];
        final read = await nextRead!;
        nextRead = i + 1 < windows.length
            ? _readDay(windows[i + 1].$1, windows[i + 1].$2, types)
            : null;

        if (!await DeviceLockService.isDeviceUnlocked()) {
          return complete(_locked(from, now, totalSent, totalAvailable));
        }

        final error = read.error;
        if (error != null) {
          if (_isProtectedDataError(error)) {
            return complete(_locked(from, now, totalSent, totalAvailable));
          }
          lastError = 'Failed to read health data: $error';
          break;
        }
        final healthData = read.data;

        totalAvailable += healthData.length;
        try {
          final uploads = prepareHealthUploads(
            points: healthData,
            collectorId: collectorId,
            platform: Platform.isIOS ? 'iOS' : 'Android',
            from: start,
            to: end,
            lastSendTime: lastSendTime,
            stepsToday: steps,
            fallbackDeviceModel: fallbackDeviceModel,
          );
          final serialized = uploads.fold<int>(
            0,
            (n, upload) => n + upload.readingCount,
          );
          if (serialized < healthData.length) {
            lastError =
                '${healthData.length - serialized} readings in a collection window '
                'could not be serialized and were skipped.';
          }
          await deliverHealthUploads(
            uploads: uploads,
            send: (upload) => uploader.send(upload, deviceId),
            saveReceipt: (receipt) =>
                StorageService.saveUploadReceipt(deviceId, receipt.document),
            onAccepted: (count) => totalSent += count,
            checkpoint: () => StorageService.updateLastDataSendTime(end),
          );
        } catch (e) {
          if (e is UploadHttpException && e.statusCode == 401) {
            await StorageService.markCodeRejected(deviceId);
            return complete(
              _codeRejected(from, now, totalSent, totalAvailable),
            );
          }
          lastError = 'Upload failed: $e';
          break;
        }

        SyncActivityNotifier.reportProgress(
          end.difference(from).inSeconds / totalSeconds,
        );
      }

      if (Platform.isAndroid &&
          lastError == null &&
          freshChangesToken != null &&
          freshChangesToken.isNotEmpty) {
        await StorageService.setHealthConnectChangesToken(freshChangesToken);
      }

      if (totalAvailable == 0) {
        return complete(
          HealthSyncResult(
            status: HealthSyncStatus.nothingToSend,
            totalSent: 0,
            totalAvailable: 0,
            rangeStart: from,
            rangeEnd: now,
          ),
        );
      }

      final status = _determineStatus(totalSent, totalAvailable, lastError);
      return complete(
        HealthSyncResult(
          status: status,
          totalSent: totalSent,
          totalAvailable: totalAvailable,
          rangeStart: from,
          rangeEnd: now,
          lastError: lastError,
        ),
      );
    } finally {
      client.close(force: true);
      activity.close();
    }
  }

  /// Health Connect only allows reads from background_fetch and reads older
  /// than 30 days with these two extra permissions, asked for separately.
  Future<void> _requestAndroidExtraAccess() async {
    try {
      if (await _health.isHealthDataInBackgroundAvailable() &&
          !await _health.isHealthDataInBackgroundAuthorized()) {
        await _health.requestHealthDataInBackgroundAuthorization();
      }
      if (await _health.isHealthDataHistoryAvailable() &&
          !await _health.isHealthDataHistoryAuthorized()) {
        await _health.requestHealthDataHistoryAuthorization();
      }
    } catch (e) {
      print('Health Connect extra access request failed: $e');
    }
  }

  HealthSyncResult _locked(DateTime from, DateTime to, int sent, int total) {
    return HealthSyncResult(
      status: HealthSyncStatus.protectedDataUnavailable,
      totalSent: sent,
      totalAvailable: total,
      rangeStart: from,
      rangeEnd: to,
      lastError: 'Protected health data is locked. Unlock the device to sync.',
    );
  }

  HealthSyncResult _codeExpired(
    DateTime from,
    DateTime to,
    int sent,
    int total,
  ) {
    return HealthSyncResult(
      status: HealthSyncStatus.codeExpired,
      totalSent: sent,
      totalAvailable: total,
      rangeStart: from,
      rangeEnd: to,
      lastError: 'Personal code expired',
    );
  }

  HealthSyncResult _codeRejected(
    DateTime from,
    DateTime to,
    int sent,
    int total,
  ) {
    return HealthSyncResult(
      status: HealthSyncStatus.codeRejected,
      totalSent: sent,
      totalAvailable: total,
      rangeStart: from,
      rangeEnd: to,
      lastError: 'Personal code rejected by server (Unauthorized)',
    );
  }

  /// Splits [from, to) at local midnights.
  List<(DateTime, DateTime)> _dayWindows(DateTime from, DateTime to) {
    final windows = <(DateTime, DateTime)>[];
    var start = from;
    while (start.isBefore(to)) {
      final nextMidnight = DateTime(start.year, start.month, start.day + 1);
      final end = nextMidnight.isBefore(to) ? nextMidnight : to;
      windows.add((start, end));
      start = end;
    }
    return windows;
  }

  /// Reads one day for all [types], querying groups of types in parallel.
  /// Never throws; a failure is returned as [_DayRead.error].
  Future<_DayRead> _readDay(
    DateTime start,
    DateTime end,
    List<HealthDataType> types,
  ) async {
    try {
      final groups = <List<HealthDataType>>[];
      for (var i = 0; i < types.length; i += _typeGroupSize) {
        final stop = i + _typeGroupSize < types.length
            ? i + _typeGroupSize
            : types.length;
        groups.add(types.sublist(i, stop));
      }
      final results = await Future.wait(
        groups.map(
          (group) => _health.getHealthDataFromTypes(
            startTime: start,
            endTime: end,
            types: group,
          ),
        ),
      );
      return _DayRead([for (final r in results) ...r], null);
    } catch (e) {
      return _DayRead(const [], e);
    }
  }

  SyncOutcome _mapOutcome(HealthSyncStatus status) {
    switch (status) {
      case HealthSyncStatus.success:
        return SyncOutcome.success;
      case HealthSyncStatus.partialSuccess:
        return SyncOutcome.incomplete;
      case HealthSyncStatus.nothingToSend:
        return SyncOutcome.nothingToSend;
      case HealthSyncStatus.permissionDenied:
      case HealthSyncStatus.protectedDataUnavailable:
      case HealthSyncStatus.codeExpired:
      case HealthSyncStatus.codeRejected:
      case HealthSyncStatus.failed:
        return SyncOutcome.failure;
    }
  }

  HealthSyncStatus _determineStatus(int sent, int total, String? error) {
    if (sent == 0) {
      return HealthSyncStatus.failed;
    }
    if (sent < total || error != null) {
      return HealthSyncStatus.partialSuccess;
    }
    return HealthSyncStatus.success;
  }

  bool _isProtectedDataError(Object error) {
    if (error is PlatformException) {
      final code = error.code.toLowerCase();
      final message = error.message?.toLowerCase() ?? '';
      final details = error.details?.toString().toLowerCase() ?? '';
      if (_protectedDataMatch(code) ||
          _protectedDataMatch(message) ||
          _protectedDataMatch(details)) {
        return true;
      }
    }

    final text = error.toString().toLowerCase();
    return _protectedDataMatch(text) ||
        (text.contains('hkerrordomain') && text.contains('code=4'));
  }

  bool _protectedDataMatch(String value) {
    if (value.isEmpty) return false;
    return value.contains('protected') &&
        (value.contains('unlock') ||
            value.contains('locked') ||
            value.contains('data is not available'));
  }

  Future<String?> _resolvePhoneModel() async {
    try {
      final plugin = DeviceInfoPlugin();
      if (Platform.isAndroid) {
        final info = await plugin.androidInfo;
        final model = info.model.trim();
        final manufacturer = info.manufacturer.trim();
        if (model.isEmpty) return null;
        final baseName =
            manufacturer.isNotEmpty &&
                !model.toLowerCase().startsWith(manufacturer.toLowerCase())
            ? '${manufacturer[0].toUpperCase()}${manufacturer.substring(1)} $model'
            : model;
        final osVer = info.version.release.trim();
        return osVer.isNotEmpty ? '$baseName (Android $osVer)' : baseName;
      }
      if (Platform.isIOS) {
        final info = await plugin.iosInfo;
        final model = info.model.trim();
        final baseName = model.isNotEmpty ? model : 'iPhone';
        final osVer = info.systemVersion.trim();
        return osVer.isNotEmpty ? '$baseName (iOS $osVer)' : baseName;
      }
    } catch (_) {
      
    }
    return null;
  }
}

class _DayRead {
  const _DayRead(this.data, this.error);

  final List<HealthDataPoint> data;
  final Object? error;
}
