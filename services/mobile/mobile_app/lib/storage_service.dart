import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'package:crypto/crypto.dart';
import 'services/health_upload.dart';

// Storage utility functions
class StorageService {
  static const polarBandSetupKey = 'polar_band_setup';
  static const polarBandConsentKey = 'polar_band_consent';
  static const String _deviceIdKey = 'device_id';
  static const String _lastDataSendKey = 'last_data_send_time';
  static const String _hcChangesTokenKey = 'health_connect_changes_token';
  static const String _initialSyncStartKey = 'initial_sync_start';
  static const String _rejectedCodeKey = 'rejected_code';
  static const String _localHealthSyncEnabledKey = 'local_health_sync_enabled';

  /// Default look-back for the first upload when no start date was chosen.
  static const Duration defaultInitialWindow = Duration(days: 30);

  // Generate and store a unique device ID
  static Future<String> getOrCreateDeviceId() async {
    final prefs = await SharedPreferences.getInstance();
    String? deviceId = prefs.getString(_deviceIdKey);

    if (deviceId == null) {
      // Generate a unique device ID
      final random = Random.secure();
      final timestamp = DateTime.now().millisecondsSinceEpoch;
      final randomPart = random.nextInt(999999).toString().padLeft(6, '0');
      deviceId =
          '${Platform.isIOS ? 'iOS' : 'Android'}_${timestamp}_$randomPart';

      // Store it for future use
      await prefs.setString(_deviceIdKey, deviceId);
    }

    return deviceId;
  }

  /// Collector identity is independent of the study authentication token.
  static Future<String> getOrCreateCollectorId() async {
    final prefs = await SharedPreferences.getInstance();
    final existing = prefs.getString('collector_id');
    if (existing != null) return existing;
    final id = newUploadKey();
    if (!await prefs.setString('collector_id', id)) {
      throw StateError('Unable to persist collector identity');
    }
    return id;
  }

  static String _receiptKey(String token) =>
      'upload_receipts_${sha256.convert(utf8.encode(token))}';

  static final _receiptUpdates = StreamController<String>.broadcast();
  static Stream<void> receiptChanges(String token) =>
      _receiptUpdates.stream.where((key) => key == _receiptKey(token)).map((_) {});

  /// Receipts contain progress metadata only, never request bodies or tokens.
  /// Retained by linked credential, so a different study cannot see them.
  static Future<void> saveUploadReceipt(
    String token,
    Map<String, dynamic> receipt,
  ) async {
    final prefs = await SharedPreferences.getInstance();
    final key = _receiptKey(token);
    final id = receipt['acceptanceId'] as String;
    // A retried acceptance and a storage-status check may arrive on different
    // isolates. Separate keys prevent a replay from overwriting checked progress.
    final slot = receipt['checkedAt'] == null ? 'accepted' : 'checked';
    final entryKey = '$key/$slot/$id';
    if (!await prefs.setString(entryKey, jsonEncode(receipt))) {
      throw StateError('Unable to persist upload receipt');
    }
    _receiptUpdates.add(key);
  }

  static Future<List<Map<String, dynamic>>> getUploadReceipts(
    String token, {bool currentEnrollmentOnly = false}
  ) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    if (currentEnrollmentOnly && prefs.getString(_deviceIdKey) != token) return [];
    final key = _receiptKey(token);
    // Earlier app versions stored all receipts for the linked credential in one map.
    final receipts =
        jsonDecode(prefs.getString(key) ?? '{}') as Map<String, dynamic>;
    void merge(String entryKey) {
      final value = prefs.getString(entryKey);
      if (value == null) return;
      final row = jsonDecode(value) as Map<String, dynamic>;
      final id = row['acceptanceId'] as String;
      final old = receipts[id] as Map?;
      if (old == null) {
        receipts[id] = row;
        return;
      }
      final oldCount = old['storedConfirmedCount'] as int? ?? 0;
      final newCount = row['storedConfirmedCount'] as int? ?? 0;
      final keepOld = oldCount > newCount ||
          (oldCount == newCount && old['checkedAt'] != null &&
           (row['checkedAt'] == null || old['checkedAt'].toString().compareTo(row['checkedAt'].toString()) > 0));
      receipts[id] = keepOld ? {...row, ...old} : {...old, ...row};
    }
    for (final entryKey in prefs.getKeys().where((k) => k.startsWith('$key/'))) {
      merge(entryKey);
    }
    return receipts.values
        .map((v) => Map<String, dynamic>.from(v as Map))
        .toList();
  }

  // Get the last time data was sent
  static Future<DateTime?> getLastDataSendTime() async {
    final prefs = await SharedPreferences.getInstance();
    final timestamp = prefs.getInt(_lastDataSendKey);
    return timestamp != null
        ? DateTime.fromMillisecondsSinceEpoch(timestamp)
        : null;
  }

  // Update the last data send time
  static Future<void> updateLastDataSendTime([DateTime? time]) async {
    final prefs = await SharedPreferences.getInstance();
    final timestamp = (time ?? DateTime.now()).millisecondsSinceEpoch;
    if (!await prefs.setInt(_lastDataSendKey, timestamp)) {
      throw StateError('Unable to persist upload checkpoint');
    }
  }

  // Set a custom device ID (for testing)
  static Future<void> setCustomDeviceId(String deviceId) async {
    final prefs = await SharedPreferences.getInstance();
    if (prefs.getString(_deviceIdKey) != deviceId) {
      await SharedPreferencesAsync().remove(polarBandConsentKey);
      await SharedPreferencesAsync().remove(polarBandSetupKey);
      await prefs.remove(_hcChangesTokenKey);
    }
    await prefs.setString(_deviceIdKey, deviceId);
    await prefs.remove(_rejectedCodeKey);
  }

  /// Removes the stored "last data send" timestamp and Health Connect changes
  /// token so the next sync performs a fresh backfill
  static Future<void> clearLastDataSendTime() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_lastDataSendKey);
    await prefs.remove(_hcChangesTokenKey);
  }

  static Future<String?> getHealthConnectChangesToken() async {
    final prefs = await SharedPreferences.getInstance();
    final token = prefs.getString(_hcChangesTokenKey);
    return (token != null && token.isNotEmpty) ? token : null;
  }

  static Future<void> setHealthConnectChangesToken(String token) async {
    final prefs = await SharedPreferences.getInstance();
    if (!await prefs.setString(_hcChangesTokenKey, token)) {
      throw StateError('Unable to persist Health Connect changes token');
    }
  }

  static Future<void> clearHealthConnectChangesToken() async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(_hcChangesTokenKey);
  }

  /// Case tokens from the study QR code are JWTs; auto-generated IDs are not.
  static bool isStudyCode(String? value) =>
      value != null && value.split('.').length == 3;

  static Future<bool> hasStudyCode() async {
    final prefs = await SharedPreferences.getInstance();
    return isStudyCode(prefs.getString(_deviceIdKey));
  }

  /// Expiry (`exp` claim) of a case token, or null if it has none.
  static DateTime? codeExpiry(String? code) {
    if (!isStudyCode(code)) return null;
    try {
      final payload = utf8.decode(
        base64Url.decode(base64Url.normalize(code!.split('.')[1])),
      );
      final exp = (jsonDecode(payload) as Map<String, dynamic>)['exp'];
      if (exp is! num) return null;
      return DateTime.fromMillisecondsSinceEpoch(exp.toInt() * 1000);
    } catch (_) {
      return null;
    }
  }

  /// Extracts the patient/case identifier (`patientId`, `caseId`, or `sub`) & fallbacks
  static String? patientIdFromCode(String? code) {
    if (!isStudyCode(code)) return null;
    try {
      final payload = utf8.decode(
        base64Url.decode(base64Url.normalize(code!.split('.')[1])),
      );
      final claims = jsonDecode(payload) as Map<String, dynamic>;
      for (final key in ['patientId', 'caseId', 'sub']) {
        final val = claims[key];
        if (val is String && val.trim().isNotEmpty) {
          return val.trim();
        }
      }
    } catch (_) {}
    return sha256.convert(utf8.encode(code!)).toString().substring(0, 16);
  }

  /// Ingest endpoint specified in the QR code JWT (for local testing)
  /// Only in [kDebugMode]; release builds always ignore this
  static String? codeEndpoint(String? code) {
    if (!kDebugMode || !isStudyCode(code)) return null;
    try {
      final payload = utf8.decode(
        base64Url.decode(base64Url.normalize(code!.split('.')[1])),
      );
      final endpoint =
          (jsonDecode(payload) as Map<String, dynamic>)['endpoint'];
      if (endpoint is String && endpoint.trim().isNotEmpty) {
        final trimmed = endpoint.trim();
        if (isAllowedDebugEndpoint(trimmed)) {
          return trimmed;
        }
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Cloud connector endpoint for local testing
  /// Only in [kDebugMode]
  static String? cloudEndpoint(String? code) {
    if (!kDebugMode || !isStudyCode(code)) return null;
    try {
      final payload = utf8.decode(
        base64Url.decode(base64Url.normalize(code!.split('.')[1])),
      );
      final map = jsonDecode(payload) as Map<String, dynamic>;
      final explicit = map['cloudEndpoint'];
      if (explicit is String && explicit.trim().isNotEmpty) {
        final trimmed = explicit.trim();
        if (isAllowedDebugEndpoint(trimmed)) {
          return trimmed.endsWith('/')
              ? trimmed.substring(0, trimmed.length - 1)
              : trimmed;
        }
      }
      final ingestEndpoint = codeEndpoint(code);
      if (ingestEndpoint != null) {
        final uri = Uri.tryParse(ingestEndpoint);
        if (uri != null && uri.path.endsWith('/import/ingest')) {
          final prefix = uri.path.substring(
            0,
            uri.path.length - '/import/ingest'.length,
          );
          return uri.replace(path: '$prefix/cloud').toString();
        }
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Validates custom debug endpoints:
  /// - [https] is always permitted
  /// - [http] is strictly limited to localhost and private LANs (10.x, 192.168.x, 172.16-31.x)
  static bool isAllowedDebugEndpoint(String url) {
    final uri = Uri.tryParse(url.trim());
    if (uri == null) return false;
    if (uri.scheme == 'https') return true;
    if (uri.scheme == 'http') {
      final host = uri.host.toLowerCase();
      if (host == 'localhost' || host == '127.0.0.1') return true;
      if (host.startsWith('10.') || host.startsWith('192.168.')) return true;
      final rfc1918_172 = RegExp(r'^172\.(1[6-9]|2[0-9]|3[0-1])\.');
      if (rfc1918_172.hasMatch(host)) return true;
      return false;
    }
    return false;
  }

  static bool isCodeExpired(String? code, {DateTime? now}) {
    final expiry = codeExpiry(code);
    return expiry != null && !expiry.isAfter(now ?? DateTime.now());
  }

  /// Remembers that the server refused [code], so the app asks for a new
  /// one instead of retrying. Cleared when another code is linked.
  static Future<void> markCodeRejected(String code) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(_rejectedCodeKey, code);
  }

  static Future<bool> currentStudyMatches(String token) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    return isStudyCode(token) && !isCodeExpired(token) &&
        prefs.getString(_deviceIdKey) == token && prefs.getString(_rejectedCodeKey) != token;
  }

  /// Whether currently linked code was marked rejected by server
  static Future<bool> isLinkedCodeRejected() async {
    final prefs = await SharedPreferences.getInstance();
    final code = prefs.getString(_deviceIdKey);
    if (!isStudyCode(code)) return false;
    return prefs.getString(_rejectedCodeKey) == code;
  }

  /// Whether currently linked code has expired by its exp timestamp
  static Future<bool> isLinkedCodeExpired() async {
    final prefs = await SharedPreferences.getInstance();
    final code = prefs.getString(_deviceIdKey);
    if (!isStudyCode(code)) return false;
    return isCodeExpired(code);
  }

  /// The linked code has expired or was refused by the server; uploads
  /// only resume after the QR code is scanned again.
  static Future<bool> isLinkedCodeUnusable() async {
    final prefs = await SharedPreferences.getInstance();
    final code = prefs.getString(_deviceIdKey);
    if (!isStudyCode(code)) return false;
    return isCodeExpired(code) || prefs.getString(_rejectedCodeKey) == code;
  }

  /// Start of the period shared on the first upload (or after a reset).
  static Future<DateTime> getInitialSyncStart() async {
    final prefs = await SharedPreferences.getInstance();
    final timestamp = prefs.getInt(_initialSyncStartKey);
    if (timestamp != null) {
      return DateTime.fromMillisecondsSinceEpoch(timestamp);
    }
    final now = DateTime.now();
    final start = now.subtract(defaultInitialWindow);
    return DateTime(start.year, start.month, start.day);
  }

  static Future<void> setInitialSyncStart(DateTime start) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setInt(_initialSyncStartKey, start.millisecondsSinceEpoch);
  }

  /// Whether local phone health store sync is enabled.
  /// Defaults to `true` so local sensor uploads remains
  static Future<bool> isLocalHealthSyncEnabled() async {
    final prefs = await SharedPreferences.getInstance();
    return prefs.getBool(_localHealthSyncEnabledKey) ?? true;
  }

  static Future<void> setLocalHealthSyncEnabled(bool enabled) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.setBool(_localHealthSyncEnabledKey, enabled);
  }

  static String _cloudConnectedKey(String provider) =>
      '${provider.toLowerCase()}_cloud_connected';
  static String _cloudUserIdKey(String provider) =>
      '${provider.toLowerCase()}_cloud_user_id';
  static String _cloudLinkedAtKey(String provider) =>
      '${provider.toLowerCase()}_cloud_linked_at';

  /// Cached cloud connection status for a provider
  static Future<bool> isCloudConnected(String provider) async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.get(_cloudConnectedKey(provider));
    if (raw is bool) return raw;
    if (raw is String) return raw.toLowerCase() == 'true';
    return false;
  }

  static Future<String?> getCloudUserId(String provider) async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.get(_cloudUserIdKey(provider));
    return raw?.toString();
  }

  static Future<DateTime?> getCloudLinkedAt(String provider) async {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.get(_cloudLinkedAtKey(provider));
    if (raw is int) {
      return DateTime.fromMillisecondsSinceEpoch(raw);
    }
    if (raw is String) {
      return DateTime.tryParse(raw);
    }
    return null;
  }

  static Future<void> setCloudConnection({
    required String provider,
    required bool connected,
    String? providerUserId,
    DateTime? linkedAt,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    final keyConnected = _cloudConnectedKey(provider);
    final keyUserId = _cloudUserIdKey(provider);
    final keyLinkedAt = _cloudLinkedAtKey(provider);

    await prefs.setBool(keyConnected, connected);
    if (!connected || providerUserId == null) {
      await prefs.remove(keyUserId);
    } else {
      await prefs.setString(keyUserId, providerUserId);
    }
    if (!connected || linkedAt == null) {
      await prefs.remove(keyLinkedAt);
    } else {
      await prefs.setInt(keyLinkedAt, linkedAt.millisecondsSinceEpoch);
    }
  }

  static Future<void> clearAllCloudConnections(
    Iterable<String> providers,
  ) async {
    final prefs = await SharedPreferences.getInstance();
    for (final provider in providers) {
      await prefs.remove(_cloudConnectedKey(provider));
      await prefs.remove(_cloudUserIdKey(provider));
      await prefs.remove(_cloudLinkedAtKey(provider));
    }
  }

  /// Backward compatible aliases for Garmin
  static Future<bool> isGarminConnected() => isCloudConnected('garmin');
  static Future<String?> getGarminUserId() => getCloudUserId('garmin');
  static Future<DateTime?> getGarminLinkedAt() => getCloudLinkedAt('garmin');
  static Future<void> setGarminConnection({
    required bool connected,
    String? providerUserId,
    DateTime? linkedAt,
  }) => setCloudConnection(
    provider: 'garmin',
    connected: connected,
    providerUserId: providerUserId,
    linkedAt: linkedAt,
  );
}
