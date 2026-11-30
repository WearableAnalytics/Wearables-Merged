import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_timezone/flutter_timezone.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../storage_service.dart';

/// Descriptor for a supported cloud wearable provider
class CloudProvider {
  const CloudProvider({
    required this.id,
    required this.name,
    required this.displayName,
    required this.description,
    this.icon,
    this.enabled = true,
  });

  /// Unique provider key matching the backend route (e.g. garmin)
  final String id;

  /// Short brand name (e.g. Garmin)
  final String name;

  /// Full display name (e.g. Garmin Connect)
  final String displayName;

  /// Human-readable explanation of what this provider syncs
  final String description;

  /// UI icon
  final IconData? icon;

  /// Whether this provider is enabled for participant connection
  final bool enabled;

  static const garmin = CloudProvider(
    id: 'garmin',
    name: 'Garmin',
    displayName: 'Garmin Connect',
    description: 'Cloud sync for Garmin watches and devices.',
    icon: Symbols.watch_sharp,
    enabled: true,
  );

  static const fitbit = CloudProvider(
    id: 'fitbit',
    name: 'Google Health',
    displayName: 'Google Health (Fitbit & Pixel Watch)',
    description: 'Cloud sync for Fitbit, Pixel Watch and Health Connect.',
    icon: Symbols.watch_button_sharp,
    enabled: true,
  );

  static const oura = CloudProvider(
    id: 'oura',
    name: 'Oura',
    displayName: 'Oura Ring',
    description: 'Cloud sync for Oura Ring.',
    icon: Symbols.ring_volume_sharp,
    enabled: true,
  );

  static const whoop = CloudProvider(
    id: 'whoop',
    name: 'Whoop',
    displayName: 'Whoop Strap',
    description: 'Cloud sync for Whoop Strap.',
    icon: Symbols.vital_signs_sharp,
    enabled: true,
  );

  static const withings = CloudProvider(
    id: 'withings',
    name: 'Withings',
    displayName: 'Withings Health',
    description: 'Cloud sync for Withings scales and devices.',
    icon: Symbols.monitor_weight_sharp,
    enabled: true,
  );

  static const polar = CloudProvider(
    id: 'polar',
    name: 'Polar',
    displayName: 'Polar Flow',
    description: 'Cloud sync for Polar watches and sensors.',
    icon: Symbols.cardiology_sharp,
    enabled: true,
  );

  /// Active providers currently enabled in the mobile app UI
  static const List<CloudProvider> activeProviders = [
    garmin,
    polar,
    fitbit,
    oura,
    whoop,
    withings,
  ];

  /// Catalog of all known cloud providers for seamless future extensions
  static const List<CloudProvider> knownProviders = [
    garmin,
    fitbit,
    oura,
    whoop,
    withings,
    polar,
  ];

  static CloudProvider find(String id) {
    return knownProviders.firstWhere(
      (p) => p.id.toLowerCase() == id.toLowerCase(),
      orElse: () => CloudProvider(
        id: id,
        name: id.isNotEmpty ? '${id[0].toUpperCase()}${id.substring(1)}' : id,
        displayName: id,
        description: 'Direct cloud sync for $id.',
      ),
    );
  }
}

class CloudConnectionStatus {
  const CloudConnectionStatus({
    required this.connected,
    required this.provider,
    required this.patientId,
    this.providerUserId,
    this.linkedAt,
    this.permissions = const [],
  });

  final bool connected;
  final String provider;
  final String patientId;
  final String? providerUserId;
  final DateTime? linkedAt;
  final List<String> permissions;
}

enum PolarMode { none, bluetooth, pending, flow, disconnecting }

typedef PolarSource = ({PolarMode mode, String? id});

class CloudConnectorException implements Exception {
  const CloudConnectorException(this.message, {this.statusCode});

  final String message;
  final int? statusCode;

  bool get isAuthError => statusCode == 401 || statusCode == 403;

  @override
  String toString() => statusCode != null
      ? 'CloudConnectorException(status $statusCode): $message'
      : 'CloudConnectorException: $message';
}

/// Client for the Wearables Cloud Connector backend (`/cloud`), managing OAuth provider linking (Garmin Connect etc.)
class CloudConnectorService {
  CloudConnectorService({
    Uri? baseUri,
    HttpClient Function()? clientFactory,
    this.timeout = const Duration(seconds: 15),
  }) : _baseUri =
           baseUri ??
           Uri.parse(
             const String.fromEnvironment(
               'CLOUD_CONNECTOR_URL',
               defaultValue: 'https://wearables.charite.de/cloud',
             ),
           ),
       _clientFactory = clientFactory ?? HttpClient.new;

  final Uri _baseUri;
  final HttpClient Function() _clientFactory;
  final Duration timeout;

  /// Resolves the target cloud-connector base URI
  /// In [kDebugMode], a study code JWT may specify a custom local gateway
  Uri baseUriFor(String deviceId) {
    if (kDebugMode) {
      final custom = StorageService.cloudEndpoint(deviceId);
      if (custom != null) {
        final parsed = Uri.tryParse(custom);
        if (parsed != null) return parsed;
      }
    }
    return _baseUri;
  }

  /// Resolves the patient identifier used by the cloud-connector for [deviceId]
  String patientIdFor(String deviceId) {
    return StorageService.patientIdFromCode(deviceId) ?? deviceId;
  }

  /// Builds the OAuth authorization initiation URL to open in the system/in-app browser (GET /cloud/auth/{provider}/login?patient_id=...)
  Uri buildOAuthLoginUri(
    String deviceId, {
    String provider = 'garmin',
    String? returnUrl,
  }) {
    final base = baseUriFor(deviceId);
    final patientId = patientIdFor(deviceId);
    final basePath = base.path.endsWith('/')
        ? base.path.substring(0, base.path.length - 1)
        : base.path;
    return base.replace(
      path: '$basePath/auth/${Uri.encodeComponent(provider)}/login',
      queryParameters: {
        'patient_id': patientId,
        if (returnUrl != null && returnUrl.isNotEmpty) 'return_url': returnUrl,
      },
    );
  }

  /// Initiates OAuth 2.0 PKCE with authenticated POST /cloud/auth/{provider}/login for JWT
  Future<Uri> initiateOAuthLogin(
    String deviceId, {
    String provider = 'garmin',
    String? returnUrl = 'wearables://oauth-callback',
  }) async {
    final base = baseUriFor(deviceId);
    final basePath = base.path.endsWith('/')
        ? base.path.substring(0, base.path.length - 1)
        : base.path;
    final uri = base.replace(
      path: '$basePath/auth/${Uri.encodeComponent(provider)}/login',
    );

    final client = _clientFactory()..connectionTimeout = timeout;
    try {
      final request = await client.postUrl(uri).timeout(timeout);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      request.headers.contentType = ContentType.json;
      if (deviceId.isNotEmpty) {
        request.headers.set(
          HttpHeaders.authorizationHeader,
          'Bearer $deviceId',
        );
      }
      request.write(
        jsonEncode({
          if (returnUrl != null && returnUrl.isNotEmpty) 'return_url': returnUrl,
          if (provider == 'polar') 'device_timezone': (await FlutterTimezone.getLocalTimezone()).identifier,
        }),
      );

      final response = await request.close().timeout(timeout);
      final body = await response
          .transform(utf8.decoder)
          .join()
          .timeout(timeout);

      if (response.statusCode == 200 || response.statusCode == 201) {
        final decoded = jsonDecode(body);
        if (decoded is Map<String, dynamic> &&
            decoded['authorization_url'] is String) {
          final authUri = Uri.tryParse(decoded['authorization_url'] as String);
          if (authUri != null) return authUri;
        }
        throw const FormatException('Unexpected OAuth initiation payload');
      }

      throw CloudConnectorException(
        'Failed to initiate $provider OAuth login',
        statusCode: response.statusCode,
      );
    } finally {
      client.close(force: true);
    }
  }

  Future<PolarSource> polarSource(String token, {String method = 'GET', String? releaseId}) async {
    final base = baseUriFor(token);
    final uri = base.replace(
      path: '${base.path.replaceFirst(RegExp(r'/$'), '')}/polar/source',
      queryParameters: releaseId == null ? null : {'selection_id': releaseId},
    );
    final client = _clientFactory()..connectionTimeout = timeout;
    try {
      final request = await client.openUrl(method, uri).timeout(timeout);
      request.followRedirects = false;
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $token');
      final response = await request.close().timeout(timeout);
      final body = await response.transform(utf8.decoder).join().timeout(timeout);
      if (response.statusCode != 200) {
        throw CloudConnectorException(
          response.statusCode == 409 ? 'The Polar source changed. Refresh before switching.' : 'Could not verify the Polar source.',
          statusCode: response.statusCode,
        );
      }
      final data = jsonDecode(body) as Map<String, dynamic>;
      final mode = PolarMode.values.byName(data['mode'] as String);
      final id = data['id'] as String?;
      if ((mode == PolarMode.bluetooth || mode == PolarMode.pending) && (id == null || id.isEmpty)) {
        throw const FormatException('Missing Polar selection ID');
      }
      return (mode: mode, id: id);
    } finally {
      client.close(force: true);
    }
  }

  Future<void> requirePolarBluetooth(String token, String selectionId) async {
    final current = await polarSource(token);
    if (current.mode != PolarMode.bluetooth || current.id != selectionId) {
      throw const CloudConnectorException('Direct Bluetooth is no longer selected.', statusCode: 409);
    }
  }

  Future<int> importPolarDay(String deviceId, DateTime day) async {
    final base = baseUriFor(deviceId);
    final uri = base.replace(path: '${base.path.replaceFirst(RegExp(r'/$'), '')}/sync/polar');
    final client = _clientFactory()..connectionTimeout = timeout;
    try {
      final request = await client.postUrl(uri).timeout(timeout);
      request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $deviceId');
      request.headers.contentType = ContentType.json;
      request.write(jsonEncode({
        'patient_id': patientIdFor(deviceId),
        'polar_date': day.toIso8601String().split('T').first,
      }));
      final response = await request.close().timeout(const Duration(minutes: 2));
      final body = await response.transform(utf8.decoder).join().timeout(timeout);
      if (response.statusCode != 200) {
        throw CloudConnectorException('Polar import failed', statusCode: response.statusCode);
      }
      final result = jsonDecode(body) as Map<String, dynamic>;
      return (result['instantaneous_count'] as int) +
          (result['duration_count'] as int) + (result['cumulative_count'] as int);
    } finally {
      client.close(force: true);
    }
  }

  /// Queries the server (GET /cloud/connections?provider=...) to verify whether the participant currently has an active cloud connection
  Future<CloudConnectionStatus> fetchConnectionStatus(
    String deviceId, {
    String provider = 'garmin',
  }) async {
    final base = baseUriFor(deviceId);
    final patientId = patientIdFor(deviceId);
    final basePath = base.path.endsWith('/')
        ? base.path.substring(0, base.path.length - 1)
        : base.path;
    final uri = base.replace(
      path: '$basePath/connections',
      queryParameters: {'provider': provider},
    );

    final client = _clientFactory()..connectionTimeout = timeout;
    try {
      final request = await client.getUrl(uri).timeout(timeout);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (deviceId.isNotEmpty) {
        request.headers.set(
          HttpHeaders.authorizationHeader,
          'Bearer $deviceId',
        );
      }
      final response = await request.close().timeout(timeout);
      final body = await response
          .transform(utf8.decoder)
          .join()
          .timeout(timeout);

      if (response.statusCode != 200) {
        throw CloudConnectorException(
          'Failed to query cloud connections',
          statusCode: response.statusCode,
        );
      }

      final decoded = jsonDecode(body);
      if (decoded is! Map<String, dynamic>) {
        throw const FormatException('Unexpected cloud connections payload');
      }
      final list = decoded['connections'];
      if (list is List) {
        for (final item in list) {
          if (item is Map<String, dynamic> &&
              item['patient_id'] == patientId &&
              (item['provider'] as String?)?.toLowerCase() ==
                  provider.toLowerCase()) {
            final linkedAtRaw = item['linked_at'];
            final permsRaw = item['permissions'];
            return CloudConnectionStatus(
              connected: true,
              provider: provider,
              patientId: patientId,
              providerUserId: item['provider_user_id'] as String?,
              linkedAt: linkedAtRaw is String
                  ? DateTime.tryParse(linkedAtRaw)
                  : null,
              permissions: permsRaw is List
                  ? permsRaw.whereType<String>().toList()
                  : const [],
            );
          }
        }
      }

      return CloudConnectionStatus(
        connected: false,
        provider: provider,
        patientId: patientId,
      );
    } finally {
      client.close(force: true);
    }
  }

  /// Communicates with the server (DELETE /cloud/connections/{provider}/{patientId}) to deregister the user at the cloud provider (e.g. Garmin API deregistration) and delete the stored OAuth tokens on the server
  Future<void> disconnect(String deviceId, {String provider = 'garmin'}) async {
    final base = baseUriFor(deviceId);
    final patientId = patientIdFor(deviceId);
    final basePath = base.path.endsWith('/')
        ? base.path.substring(0, base.path.length - 1)
        : base.path;
    final uri = base.replace(
      path:
          '$basePath/connections/${Uri.encodeComponent(provider)}/${Uri.encodeComponent(patientId)}',
    );

    final client = _clientFactory()..connectionTimeout = timeout;
    try {
      final request = await client.deleteUrl(uri).timeout(timeout);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (deviceId.isNotEmpty) {
        request.headers.set(
          HttpHeaders.authorizationHeader,
          'Bearer $deviceId',
        );
      }
      final response = await request.close().timeout(timeout);
      await response.drain<void>().timeout(timeout);

      // 200 OK = disconnected on server; 404 Not Found = already absent on server
      if (response.statusCode != 200 && response.statusCode != 404) {
        throw CloudConnectorException(
          'Server could not remove $provider connection',
          statusCode: response.statusCode,
        );
      }
    } finally {
      client.close(force: true);
    }
  }
}
