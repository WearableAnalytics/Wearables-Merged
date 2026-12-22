import 'dart:async';

import 'package:flutter/material.dart';
import 'package:material_symbols_icons/symbols.dart';
import 'package:package_info_plus/package_info_plus.dart';

import '../app_config.dart';
import '../services/cloud_connector_service.dart';
import '../services/notification_service.dart';
import '../state/app_state.dart';
import '../theme/app_theme.dart';
import '../utils/formatting.dart';
import 'polar_source_page.dart';
import '../widgets/study_code_entry.dart';
import '../widgets/study_info_link.dart';
import '../widgets/sync_mode_dialog.dart';

/// Third tab: the linked study code, sharing options, data sources and app information.
class StudyPage extends StatefulWidget {
  const StudyPage({super.key, required this.state});

  final AppState state;

  @override
  State<StudyPage> createState() => _StudyPageState();
}

class _StudyPageState extends State<StudyPage> with WidgetsBindingObserver {
  bool _showCode = false;
  String? _awaitingAuthProvider;
  String _version = '';
  Timer? _cloudRefreshTimer;

  AppState get state => widget.state;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    state.oauthCallbackCount.addListener(_onAuthReturned);
    if (state.isLinked && !state.isCodeUnusable) {
      state.refreshCloudCapabilities();
      state.refreshCloudStatusesQuietly();
    }
    _cloudRefreshTimer = Timer.periodic(const Duration(seconds: 30), (_) {
      if (!mounted ||
          !state.isLinked ||
          state.isCodeUnusable ||
          _awaitingAuthProvider != null) {
        return;
      }
      if (WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) {
        state.refreshCloudStatusesQuietly();
      }
    });
    PackageInfo.fromPlatform().then((info) {
      if (mounted) {
        setState(() => _version = '${info.version} (${info.buildNumber})');
      }
    });
  }

  @override
  void didUpdateWidget(covariant StudyPage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.state != widget.state) {
      oldWidget.state.oauthCallbackCount.removeListener(_onAuthReturned);
      widget.state.oauthCallbackCount.addListener(_onAuthReturned);
    }
  }

  @override
  void dispose() {
    _cloudRefreshTimer?.cancel();
    state.oauthCallbackCount.removeListener(_onAuthReturned);
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState lifecycleState) {
    if (lifecycleState == AppLifecycleState.resumed) {
      if (_awaitingAuthProvider != null) {
        _onAuthReturned();
      } else if (state.isLinked && !state.isCodeUnusable) {
        state.refreshCloudStatusesQuietly(force: true);
      }
    }
  }

  void _onAuthReturned() {
    final providerId = _awaitingAuthProvider;
    if (providerId == null) return;
    _awaitingAuthProvider = null;
    _checkCloudAfterAuth(CloudProvider.find(providerId));
  }

  Future<void> _checkCloudAfterAuth(CloudProvider provider) async {
    try {
      final wasConnected = state.isCloudConnected(provider.id);
      CloudConnectionStatus? lastStatus;

      // Poll with brief retries
      const retryDelays = [
        Duration(milliseconds: 400),
        Duration(milliseconds: 800),
        Duration(milliseconds: 1200),
      ];

      for (final delay in retryDelays) {
        await Future.delayed(delay);
        if (!mounted) return;
        lastStatus = await state.refreshCloudStatus(provider.id);
        if (lastStatus.connected) {
          break;
        }
      }

      if (!mounted) return;
      if (lastStatus != null && lastStatus.connected) {
        if (!wasConnected) {
          _toast('${provider.name} Cloud connected.');
          await _promptSyncModeAfterConnect(provider);
        } else {
          _toast('${provider.name} Cloud connection is active.');
        }
      } else {
        _toast('${provider.name} Cloud is not connected yet.');
      }
      await state.load();
      if (mounted) setState(() {});
    } catch (e) {
      await _handleCloudActionError(
        e,
        'Could not verify ${provider.name} connection: $e',
      );
    }
  }

  Future<void> _handleCloudActionError(
    Object error,
    String fallbackMessage, {
    String? rescanSuffix,
  }) async {
    if (!mounted) return;
    if (error is CloudConnectorException && error.isAuthError) {
      final suffix = rescanSuffix != null ? ' $rescanSuffix' : '';
      await _promptRescanCode(
        'The server rejected your personal code (Status ${error.statusCode}). '
        'Please scan a new QR code$suffix.',
      );
    } else {
      _toast(fallbackMessage);
    }
  }

  Future<void> _promptSyncModeAfterConnect(CloudProvider provider) async {
    if (!mounted) return;
    await promptSyncModeAfterConnect(context, state, provider);
  }

  Future<void> _promptRescanCode(String message) async {
    if (!mounted) return;
    final rescan = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('New QR code required'),
        content: Text(message),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(minimumSize: const Size(0, 44)),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Scan QR code'),
          ),
        ],
      ),
    );
    if (rescan == true && mounted) {
      await _changeCode(scan: true);
    }
  }

  Future<bool> _ensureUsableCode(String actionSuffix) async {
    if (!state.isCodeUnusable) return true;
    await _promptRescanCode(
      'Your personal code expired or was rejected by the server. '
      'Please scan a new QR code $actionSuffix.',
    );
    return !state.isCodeUnusable;
  }

  Future<void> _connectCloud(CloudProvider provider) async {
    if (provider.id == 'polar' && state.isLinked && !state.isCodeUnusable) {
      await PolarSourcePage.open(context, state, PolarConnectionMethod.flow);
      return;
    }
    if (!state.isLinked) {
      _toast('Please link your personal QR code first.');
      return;
    }
    if (!await _ensureUsableCode('before connecting ${provider.name}')) return;
    _awaitingAuthProvider = provider.id;
    try {
      final launched = await state.startCloudConnect(provider.id);
      if (!mounted) return;
      if (!launched) {
        _awaitingAuthProvider = null;
        _toast('Could not open ${provider.name} login page.');
      }
    } catch (e) {
      _awaitingAuthProvider = null;
      await _handleCloudActionError(
        e,
        'Could not start ${provider.name} connection: $e',
        rescanSuffix: 'before connecting ${provider.name}',
      );
    }
  }

  Future<void> _refreshCloudStatus(CloudProvider provider) async {
    try {
      final wasConnected = state.isCloudConnected(provider.id);
      final status = await state.refreshCloudStatus(provider.id);
      if (!mounted) return;
      if (status.connected) {
        if (!wasConnected) {
          await _promptSyncModeAfterConnect(provider);
        } else {
          _toast('${provider.name} Cloud is connected.');
        }
      } else {
        _toast('${provider.name} Cloud is not connected yet.');
      }
      await state.load();
      if (mounted) setState(() {});
    } catch (e) {
      await _handleCloudActionError(
        e,
        'Failed to check ${provider.name} Cloud status.',
      );
    }
  }

  Future<void> _offerLocalDisconnectFallback({
    required String title,
    required String message,
    required Future<void> Function() onForceLocal,
    required String successToast,
  }) async {
    if (!mounted) return;
    final removeLocally = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: Text(message),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              minimumSize: const Size(0, 44),
              backgroundColor: AppColors.coral,
            ),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Remove locally'),
          ),
        ],
      ),
    );
    if (removeLocally == true && mounted) {
      await onForceLocal();
      if (mounted) _toast(successToast);
    }
  }

  Future<void> _offerAuthDisconnectRecovery({
    required String targetDescription,
    required Future<void> Function() onRetryServerDisconnect,
    required Future<void> Function() onForceLocal,
    required String localSuccessToast,
  }) async {
    if (!mounted) return;
    final choice = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Could not remove on server'),
        content: Text(
          'Your personal code expired or was rejected by the server, so $targetDescription still remains active on the server and will continue syncing.\n\n'
          'Scan a new QR code to remove it from the server, or remove it from this device only.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, 'cancel'),
            child: const Text('Cancel'),
          ),
          TextButton(
            style: TextButton.styleFrom(foregroundColor: AppColors.coral),
            onPressed: () => Navigator.pop(ctx, 'local'),
            child: const Text('Remove on device only'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(minimumSize: const Size(0, 44)),
            onPressed: () => Navigator.pop(ctx, 'rescan'),
            child: const Text('Scan QR code'),
          ),
        ],
      ),
    );
    if (!mounted || choice == null || choice == 'cancel') return;
    if (choice == 'local') {
      await onForceLocal();
      if (mounted) _toast(localSuccessToast);
      return;
    }
    if (choice == 'rescan') {
      final previousPatient = state.isLinked
          ? CloudConnectorService().patientIdFor(state.deviceId)
          : null;
      await _changeCode(scan: true);
      if (!mounted || state.isCodeUnusable) return;
      final newPatient = state.isLinked
          ? CloudConnectorService().patientIdFor(state.deviceId)
          : null;
      if (previousPatient != null && previousPatient == newPatient) {
        await onRetryServerDisconnect();
      }
    }
  }

  Future<void> _openHistoricalSyncDialog(CloudProvider provider) async {
    if (!await _ensureUsableCode('before requesting historical data') ||
        !mounted) {
      return;
    }
    final studyToken = state.deviceId;
    final remaining = state.cloudHistoryCooldownRemaining(provider.id);
    if (remaining > Duration.zero) {
      final secs = (remaining.inMilliseconds / 1000).ceil();
      _toast(
        'Please wait ${secs}s before requesting historical ${provider.name} data again.',
      );
      return;
    }
    final allowPreAuthSupported = state.isCloudPreAuthAllowed(provider.id);
    final requiresHistoricalPerm =
        state.cloudRequiresHistoricalPermission(provider.id);
    final hasHistoricalPerm = state.cloudHasHistoricalPermission(provider.id);
    final dayOptions = state.cloudBackfillDayOptions(provider.id);
    var selectedDays = dayOptions.contains(30) ? 30 : dayOptions.last;
    DateTime? selectedDate;
    var allowPreAuth = state.cloudAllowPreAuthHistory(provider.id);

    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDialogState) => AlertDialog(
          title: Text('Send historical ${provider.name} data'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                'Choose how many past days of ${provider.name} data to request from the server:',
              ),
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                children: [
                  for (final days in dayOptions)
                    ChoiceChip(
                      label: Text('$days days'),
                      selected: selectedDate == null && selectedDays == days,
                      onSelected: (_) => setDialogState(() {
                        selectedDate = null;
                        selectedDays = days;
                      }),
                    ),
                ],
              ),
              if (provider.supportsDateBackfill)
                TextButton.icon(
                  icon: const Icon(Icons.calendar_today),
                  label: Text(selectedDate == null
                      ? 'Choose a specific day'
                      : MaterialLocalizations.of(ctx).formatMediumDate(selectedDate!)),
                  onPressed: () async {
                    final today = DateUtils.dateOnly(DateTime.now());
                    final day = await showDatePicker(
                      context: ctx,
                      initialDate: selectedDate ?? today,
                      firstDate: today.subtract(Duration(days: state.cloudMaxBackfillDays(provider.id) - 1)),
                      lastDate: today,
                    );
                    if (day != null && ctx.mounted) setDialogState(() => selectedDate = day);
                  },
                ),
              if (allowPreAuthSupported) ...[
                const SizedBox(height: 12),
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Include pre-link history'),
                  subtitle: const Text(
                    'Allow requesting data recorded before connecting.',
                  ),
                  value: allowPreAuth,
                  onChanged: (v) => setDialogState(() => allowPreAuth = v),
                ),
              ],
              if (requiresHistoricalPerm && !hasHistoricalPerm) ...[
                const SizedBox(height: 12),
                const Text(
                  'Note: Your connection does not currently list HISTORICAL_DATA_EXPORT permission. Re linking with historical export consent may be required.',
                  style: TextStyle(fontSize: 12, color: AppColors.textMuted),
                ),
              ],
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              style: FilledButton.styleFrom(minimumSize: const Size(0, 44)),
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Start sync'),
            ),
          ],
        ),
      ),
    );
    if (confirmed != true || !mounted || state.deviceId != studyToken) return;

    try {
      if (allowPreAuthSupported &&
          allowPreAuth != state.cloudAllowPreAuthHistory(provider.id)) {
        await state.setCloudPreAuthHistory(provider.id, allowPreAuth);
      }
      final result = await state.triggerCloudHistorySync(
        provider.id,
        days: selectedDate == null ? selectedDays : 1,
        targetDate: selectedDate,
        allowPreAuth: allowPreAuthSupported && allowPreAuth,
      );
      if (!mounted) return;
      if (state.deviceId != studyToken) return;
      if (result.status == 'synced' && result.recordsAccepted != null) {
        _toast(result.recordsAccepted == 0
            ? 'No readings available for this period.'
            : '${result.recordsAccepted} readings accepted for processing.');
      } else if (result.status == 'partial' || result.status == 'failed') {
        _toast('Historical ${provider.name} import ${result.status}. Check the connection and retry.');
      } else if (result.triggered.isNotEmpty) {
        _toast(
          'Historical ${provider.name} sync started (${result.triggered.join(', ')}).',
        );
      } else if (result.alreadyRequested.isNotEmpty) {
        _toast(
          'Historical ${provider.name} data was already requested for this period.',
        );
      } else {
        _toast('Historical ${provider.name} sync status: ${result.status}.');
      }
    } catch (e) {
      await _handleCloudActionError(
        e,
        'Could not start historical ${provider.name} sync: $e',
      );
    }
  }

  Future<void> _confirmDisconnectCloud(CloudProvider provider) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Remove ${provider.name} Cloud connection?'),
        content: Text(
          'This will deregister your ${provider.name} account on the server and stop '
          'direct cloud synchronization.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              minimumSize: const Size(0, 44),
              backgroundColor: AppColors.coral,
            ),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Remove'),
          ),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    try {
      final result = await state.disconnectCloud(provider.id);
      if (!mounted) return;
      if (result.serverDisconnected) {
        _toast('${provider.name} Cloud connection removed from server.');
      } else if (result.authRejected) {
        await _offerAuthDisconnectRecovery(
          targetDescription: 'your ${provider.name} Cloud connection',
          onRetryServerDisconnect: () async {
            final retried = await state.disconnectCloud(provider.id);
            if (mounted && retried.serverDisconnected) {
              _toast('${provider.name} Cloud connection removed from server.');
            }
          },
          onForceLocal: () =>
              state.disconnectCloud(provider.id, localOnly: true),
          localSuccessToast:
              '${provider.name} Cloud removed from this device only (still active on server).',
        );
      }
    } catch (e) {
      if (!mounted) return;
      await _offerLocalDisconnectFallback(
        title: 'Server unreachable',
        message:
            'Could not remove ${provider.name} Cloud connection on the server ($e). '
            'The connection stays active on the server. Remove it from this device only?',
        onForceLocal: () =>
            state.disconnectCloud(provider.id, localOnly: true),
        successToast:
            '${provider.name} Cloud removed from this device only.',
      );
    }
  }

  Future<void> _confirmDisconnectAllCloud(List<CloudProvider> providers) async {
    final names = providers.map((p) => p.name).join(', ');
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Remove all cloud connections?'),
        content: Text(
          'This will deregister all ${providers.length} connected cloud accounts ($names) on the server and stop direct cloud synchronization.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              minimumSize: const Size(0, 44),
              backgroundColor: AppColors.coral,
            ),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Remove all'),
          ),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    try {
      final results = await state.disconnectAllCloudConnections();
      if (!mounted) return;
      if (results.any((r) => r.authRejected && !r.removedLocally)) {
        await _offerAuthDisconnectRecovery(
          targetDescription: 'your active cloud connections ($names)',
          onRetryServerDisconnect: () async {
            final retried = await state.disconnectAllCloudConnections();
            if (mounted && retried.every((r) => r.serverDisconnected)) {
              _toast('All cloud connections removed from server.');
            }
          },
          onForceLocal: () =>
              state.disconnectAllCloudConnections(localOnly: true),
          localSuccessToast:
              'Cloud connections removed from this device only (still active on server).',
        );
      } else {
        _toast('All cloud connections removed from server.');
      }
    } catch (e) {
      if (!mounted) return;
      await _offerLocalDisconnectFallback(
        title: 'Server unreachable',
        message:
            'Could not remove remaining cloud connections on the server ($e). '
            'They remain active on the server. Remove them from this device only?',
        onForceLocal: () =>
            state.disconnectAllCloudConnections(localOnly: true),
        successToast:
            'Remaining cloud connections removed from this device only.',
      );
    }
  }

  Future<void> _toggleLocalSync(bool enabled) async {
    await state.setLocalHealthSyncEnabled(enabled);
    if (!mounted) return;
    final cloudLabel = state.cloudTileLabel;
    if (!enabled && state.hasAnyCloudConnection) {
      _toast('$cloudLabel-only mode active. Local phone uploads paused.');
    } else if (!enabled && !state.hasAnyCloudConnection) {
      _toast(
        'Local ${AppConfig.healthStore} uploads paused. Connect a Cloud wearable below for cloud sync.',
      );
    } else if (enabled && state.hasAnyCloudConnection) {
      _toast(
        'Parallel sync active (${AppConfig.healthStore} + $cloudLabel).',
      );
    } else {
      _toast('${AppConfig.healthStore} synchronization enabled.');
    }
  }

  Future<void> _changeCode({required bool scan}) async {
    final rootContext = Navigator.of(context, rootNavigator: true).context;
    final code = scan
        ? await scanStudyCode(context)
        : await enterStudyCodeManually(context);
    if (code == null || !mounted) return;
    if (state.isCodeUnusable) {
      // Replacing an expired or rejected code: continue where sharing stopped.
      await state.linkStudyCode(code, resetLastSync: false);
      final restored = await state.restoreCloudConnections();
      if (!mounted) return;
      _toast('Personal code linked. Sharing continues.');
      if (restored.isNotEmpty && rootContext.mounted) {
        await promptSyncModeAfterRestore(rootContext, state, restored);
      }
      if (state.localHealthSyncEnabled) {
        await state.syncNow();
      }
      return;
    }
    if (code == state.deviceId) {
      _toast('This personal code is already linked.');
      return;
    }
    final reset = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Link new personal code?'),
        content: Text(
          'Future uploads will belong to the new code. Should the period since '
          '${formatDate(state.initialSyncStart)} be shared again for it?',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Only new data'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(minimumSize: const Size(0, 44)),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Share again'),
          ),
        ],
      ),
    );
    if (reset == null) return;
    await state.linkStudyCode(code, resetLastSync: reset);
    final restored = await state.restoreCloudConnections();
    if (!mounted) return;
    if (restored.isNotEmpty && rootContext.mounted) {
      await promptSyncModeAfterRestore(rootContext, state, restored);
    } else {
      _toast('New personal code linked.');
    }
  }

  Future<void> _confirmReset() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Share the full period again?'),
        content: Text(
          'The next upload will include all data since '
          '${formatDate(state.initialSyncStart)}, including data that was '
          'already shared.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(minimumSize: const Size(0, 44)),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Reset'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    await state.resetLastSync();
    _toast(
      'The next upload will start from ${formatDate(state.initialSyncStart)}.',
    );
  }

  Future<void> _pickStartDate() async {
    final now = DateTime.now();
    final picked = await showDatePicker(
      context: context,
      initialDate: state.initialSyncStart,
      firstDate: DateTime(now.year - 5),
      lastDate: now,
      helpText: 'Share data from',
    );
    if (picked == null) return;
    await state.setInitialSyncStart(picked);
  }

  void _toast(String message) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(SnackBar(content: Text(message)));
  }

  String _masked(String code) {
    if (code.length <= 12) return code;
    return '${code.substring(0, 6)}••••••${code.substring(code.length - 6)}';
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Account')),
      body: ListenableBuilder(
        listenable: state,
        builder: (context, _) => RefreshIndicator(
          onRefresh: () => state.refreshCloudStatusesQuietly(force: true),
          child: ListView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: const EdgeInsets.fromLTRB(20, 8, 20, 32),
          children: [
            _SectionLabel('Personal code'),
            Card(
              child: Column(
                children: [
                  ListTile(
                    leading: const Icon(Symbols.verified_user_sharp),
                    title: Text(
                      !state.isLinked
                          ? 'Not linked'
                          : state.codeRejected
                          ? 'Rejected by server, please scan your QR code again'
                          : state.codeExpired
                          ? 'Expired, please scan your QR code again'
                          : 'Linked',
                    ),
                    subtitle: Text(
                      state.isLinked
                          ? (_showCode
                                ? state.deviceId
                                : _masked(state.deviceId))
                          : 'Scan the QR code from your information sheet.',
                      style: _showCode
                          ? const TextStyle(fontFamily: 'Menlo', fontSize: 11)
                          : null,
                    ),
                    trailing: state.isLinked
                        ? IconButton(
                            tooltip: _showCode ? 'Hide code' : 'Show code',
                            icon: Icon(
                              _showCode
                                  ? Symbols.visibility_off_sharp
                                  : Symbols.visibility_sharp,
                            ),
                            onPressed: () =>
                                setState(() => _showCode = !_showCode),
                          )
                        : null,
                  ),
                  const Divider(indent: 20, endIndent: 20),
                  ListTile(
                    leading: const Icon(Symbols.qr_code_scanner_sharp),
                    title: const Text('Scan new QR code'),
                    trailing: const Icon(Symbols.chevron_right_sharp),
                    onTap: () => _changeCode(scan: true),
                  ),
                  ListTile(
                    leading: const Icon(Symbols.keyboard_sharp),
                    title: const Text('Enter code manually'),
                    trailing: const Icon(Symbols.chevron_right_sharp),
                    onTap: () => _changeCode(scan: false),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 24),
            _SectionLabel('Sharing'),
            Card(
              child: Column(
                children: [
                  ListTile(
                    leading: const Icon(Symbols.schedule_sharp),
                    title: const Text('Shared up to'),
                    trailing: Text(
                      state.lastSendTime == null
                          ? 'Not yet'
                          : formatDateTime(state.lastSendTime!),
                      style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                        color: AppColors.textMuted,
                      ),
                    ),
                  ),
                  const Divider(indent: 20, endIndent: 20),
                  Theme(
                    data: Theme.of(
                      context,
                    ).copyWith(dividerColor: Colors.transparent),
                    child: ExpansionTile(
                      leading: const Icon(Symbols.tune_sharp),
                      title: const Text('More settings'),
                      tilePadding: const EdgeInsets.symmetric(horizontal: 20),
                      childrenPadding: const EdgeInsets.only(bottom: 8),
                      iconColor: AppColors.blue,
                      children: [
                        ListTile(
                          leading: const Icon(Symbols.event_sharp),
                          title: const Text('Share data from'),
                          subtitle: const Text(
                            'Start of the first upload and of uploads after a reset.',
                          ),
                          trailing: _Pill(formatDate(state.initialSyncStart)),
                          onTap: _pickStartDate,
                        ),
                        ListTile(
                          leading: const Icon(Symbols.restart_alt_sharp),
                          title: const Text('Share full period again'),
                          subtitle: const Text(
                            'Resets the last upload time. Use for a new participant.',
                          ),
                          onTap: _confirmReset,
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 24),
            _SectionLabel('Data sources'),
            Builder(
              builder: (context) {
                final activeCloud = state.connectedCloudProviders;
                final availableCloud = state.availableCloudProviders;
                final reauthCloud = state.cloudProvidersNeedingReauth;
                final hasReauth = reauthCloud.isNotEmpty;
                return Card(
                  child: Column(
                    children: [
                      if (state.isLinked && !state.isCodeUnusable) ...[
                        BluetoothSourceLink(state: state),
                        const Divider(indent: 20, endIndent: 20),
                      ],
                      SwitchListTile(
                        secondary: const Icon(Symbols.favorite_sharp),
                        title: Text(AppConfig.healthStore),
                        subtitle: Text(
                          state.localHealthSyncEnabled &&
                                  state.hasAnyCloudConnection
                              ? 'Syncing local phone data in parallel with ${state.cloudTileLabel}.'
                              : state.localHealthSyncEnabled
                              ? 'Syncs health data stored on this ${AppConfig.deviceName}.'
                              : state.hasAnyCloudConnection
                              ? 'Paused - using ${state.cloudTileLabel} only (no phone upload needed).'
                              : 'Paused - enable or connect a Cloud wearable below.',
                        ),
                        value: state.localHealthSyncEnabled,
                        activeThumbColor: AppColors.blue,
                        onChanged: _toggleLocalSync,
                      ),
                      if (activeCloud.isNotEmpty) ...[
                        const Divider(indent: 20, endIndent: 20),
                        Theme(
                          data: Theme.of(
                            context,
                          ).copyWith(dividerColor: Colors.transparent),
                          child: ExpansionTile(
                            key: const Key('active_cloud_providers_dropdown'),
                            initiallyExpanded: hasReauth,
                            leading: Icon(
                              hasReauth
                                  ? Symbols.warning_sharp
                                  : Symbols.cloud_done_sharp,
                              color: hasReauth
                                  ? AppColors.coral
                                  : AppColors.success,
                            ),
                            title: Text(
                              'Active cloud connections (${activeCloud.length})',
                            ),
                            subtitle: Text(
                              hasReauth
                                  ? 'Reconnect needed: ${reauthCloud.map((p) => p.name).join(', ')}'
                                  : activeCloud.map((p) => p.name).join(', '),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: hasReauth
                                  ? const TextStyle(
                                      color: AppColors.coral,
                                      fontWeight: FontWeight.w600,
                                    )
                                  : null,
                            ),
                            tilePadding: const EdgeInsets.symmetric(
                              horizontal: 20,
                            ),
                            childrenPadding: const EdgeInsets.only(bottom: 8),
                            iconColor: AppColors.blue,
                            children: [
                              for (var i = 0; i < activeCloud.length; i++) ...[
                                if (i > 0)
                                  const Divider(
                                    indent: 20,
                                    endIndent: 20,
                                    height: 8,
                                  ),
                                _CloudProviderTile(
                                  provider: activeCloud[i],
                                  connectionEnabled: state.isCloudConnectionEnabled(activeCloud[i].id),
                                  connected: true,
                                  needsReauth: state.cloudNeedsReauth(
                                    activeCloud[i].id,
                                  ),
                                  busy: state.isCloudBusy(activeCloud[i].id),
                                  supportsHistoricalBackfill:
                                      state.isCloudHistorySupported(
                                        activeCloud[i].id,
                                      ),
                                  backfillEnabled: state.isCloudBackfillEnabled(
                                    activeCloud[i].id,
                                  ),
                                  hasHistoricalPermission:
                                      state.cloudHasHistoricalPermission(
                                        activeCloud[i].id,
                                      ),
                                  onRefresh: () =>
                                      _refreshCloudStatus(activeCloud[i]),
                                  onConnect: () => _connectCloud(activeCloud[i]),
                                  onHistoricalSync: () =>
                                      _openHistoricalSyncDialog(activeCloud[i]),
                                  onDisconnect: () =>
                                      _confirmDisconnectCloud(activeCloud[i]),
                                ),
                              ],
                              if (activeCloud.length > 1) ...[
                                const Divider(indent: 20, endIndent: 20),
                                ListTile(
                                  leading: const Icon(
                                    Symbols.link_off_sharp,
                                    color: AppColors.coral,
                                  ),
                                  title: const Text(
                                    'Remove all cloud connections',
                                    style: TextStyle(
                                      color: AppColors.coral,
                                      fontWeight: FontWeight.w600,
                                    ),
                                  ),
                                  trailing: state.isAnyCloudBusy
                                      ? const SizedBox(
                                          width: 20,
                                          height: 20,
                                          child: CircularProgressIndicator(
                                            strokeWidth: 2,
                                          ),
                                        )
                                      : null,
                                  onTap: state.isAnyCloudBusy
                                      ? null
                                      : () => _confirmDisconnectAllCloud(
                                            activeCloud,
                                          ),
                                ),
                              ],
                            ],
                          ),
                        ),
                      ],
                      if (availableCloud.isNotEmpty) ...[
                        const Divider(indent: 20, endIndent: 20),
                        Theme(
                          data: Theme.of(
                            context,
                          ).copyWith(dividerColor: Colors.transparent),
                          child: ExpansionTile(
                            key: const Key('cloud_providers_dropdown'),
                            leading: const Icon(Symbols.cloud_sync_sharp),
                            title: Text(
                              activeCloud.isEmpty
                                  ? 'Connect cloud provider'
                                  : 'Connect another cloud provider',
                            ),
                            subtitle: Text(
                              availableCloud.map((p) => p.name).join(', '),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            ),
                            tilePadding: const EdgeInsets.symmetric(
                              horizontal: 20,
                            ),
                            childrenPadding: const EdgeInsets.only(bottom: 8),
                            iconColor: AppColors.blue,
                            children: [
                              for (final provider in availableCloud)
                                _CloudProviderTile(
                                  provider: provider,
                                  connectionEnabled: state.isCloudConnectionEnabled(provider.id),
                                  connected: false,
                                  busy: state.isCloudBusy(provider.id),
                                  onRefresh: () =>
                                      _refreshCloudStatus(provider),
                                  onConnect: () => _connectCloud(provider),
                                  onDisconnect: () =>
                                      _confirmDisconnectCloud(provider),
                                ),
                            ],
                          ),
                        ),
                      ],
                    ],
                  ),
                );
              },
            ),
            const SizedBox(height: 24),
            _SectionLabel('About'),
            Card(
              child: Column(
                children: [
                  if (AppConfig.studyInfoUrl.isNotEmpty) ...[
                    ListTile(
                      leading: const Icon(Symbols.info_sharp),
                      title: const Text('About the Charité Wearables platform'),
                      trailing: const Icon(Symbols.open_in_new_sharp, size: 20),
                      onTap: openStudyInfo,
                    ),
                    const Divider(indent: 20, endIndent: 20),
                  ],
                  ListTile(
                    leading: const Icon(Symbols.account_balance_sharp),
                    title: const Text(AppConfig.institute),
                    subtitle: Text(
                      _version.isEmpty
                          ? AppConfig.institution
                          : '${AppConfig.institution}\nVersion $_version',
                    ),
                    onTap: AppConfig.enableNotificationSimulation
                        ? () {
                            NotificationService.showTestNotification();
                            _toast('Test notification sent!');
                          }
                        : null,
                  ),
                ],
              ),
            ),
          ],
          ),
        ),
      ),
    );
  }
}

class _SectionLabel extends StatelessWidget {
  const _SectionLabel(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(4, 0, 4, 10),
      child: Text(
        text.toUpperCase(),
        style: Theme.of(context).textTheme.labelMedium?.copyWith(
          color: AppColors.textMuted,
          letterSpacing: 0.8,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }
}

class _Pill extends StatelessWidget {
  const _Pill(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
      decoration: BoxDecoration(
        color: AppColors.blueSoft,
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        text,
        style: const TextStyle(
          color: AppColors.blue,
          fontWeight: FontWeight.w600,
        ),
      ),
    );
  }
}

class _CloudProviderTile extends StatelessWidget {
  const _CloudProviderTile({
    required this.provider,
    required this.connected,
    required this.connectionEnabled,
    required this.busy,
    this.needsReauth = false,
    this.supportsHistoricalBackfill = false,
    this.backfillEnabled = false,
    this.hasHistoricalPermission = false,
    required this.onRefresh,
    required this.onConnect,
    this.onHistoricalSync,
    required this.onDisconnect,
  });

  final CloudProvider provider;
  final bool connected;
  final bool connectionEnabled;
  final bool busy;
  final bool needsReauth;
  final bool supportsHistoricalBackfill;
  final bool backfillEnabled;
  final bool hasHistoricalPermission;
  final VoidCallback onRefresh;
  final VoidCallback onConnect;
  final VoidCallback? onHistoricalSync;
  final VoidCallback onDisconnect;

  @override
  Widget build(BuildContext context) {
    if (!connected) {
      return ListTile(
        leading: Icon(provider.icon ?? Symbols.watch_sharp),
        title: Text(provider.connectLabel),
        enabled: connectionEnabled,
        subtitle: Text(
          connectionEnabled
              ? provider.description
              : '${provider.displayName} is currently unavailable.',
        ),
        trailing: busy
            ? const SizedBox(
                width: 20,
                height: 20,
                child: CircularProgressIndicator(strokeWidth: 2),
              )
            : const Icon(Symbols.open_in_new_sharp, size: 20),
        onTap: busy || !connectionEnabled ? null : onConnect,
      );
    }

    final trailingWidget = busy
        ? const SizedBox(
            width: 20,
            height: 20,
            child: CircularProgressIndicator(strokeWidth: 2),
          )
        : Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              IconButton(
                tooltip: 'Check ${provider.name} connection status',
                icon: const Icon(Symbols.refresh_sharp),
                onPressed: onRefresh,
              ),
              IconButton(
                tooltip: 'Remove ${provider.name} Cloud connection',
                icon: const Icon(
                  Symbols.link_off_sharp,
                  color: AppColors.coral,
                ),
                onPressed: onDisconnect,
              ),
            ],
          );

    final statusIconColor = needsReauth ? AppColors.coral : AppColors.success;
    final statusSubtitle = needsReauth
        ? Text(
            'Connection expired - tap Reconnect to resume sync',
            style: const TextStyle(
              color: AppColors.coral,
              fontWeight: FontWeight.w600,
            ),
          )
        : Text(
            connectionEnabled
                ? 'Direct cloud sync active'
                : '${provider.displayName} sharing is paused.',
          );

    final reconnectAction = needsReauth && connectionEnabled
        ? Padding(
            padding: const EdgeInsets.fromLTRB(60, 2, 20, 8),
            child: OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                foregroundColor: AppColors.coral,
                side: const BorderSide(color: AppColors.coral),
              ),
              onPressed: busy ? null : onConnect,
              icon: const Icon(Symbols.refresh_sharp, size: 18),
              label: Text('Reconnect ${provider.name}'),
            ),
          )
        : null;

    if (!supportsHistoricalBackfill) {
      final tile = ListTile(
        leading: Icon(
          provider.icon ?? Symbols.watch_sharp,
          color: statusIconColor,
        ),
        title: Text(provider.displayName),
        subtitle: statusSubtitle,
        onTap: (needsReauth || provider.id == 'polar') && !busy
            ? onConnect
            : null,
        trailing: trailingWidget,
      );
      if (reconnectAction == null) return tile;
      return Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [tile, reconnectAction],
      );
    }

    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ListTile(
          contentPadding: const EdgeInsets.fromLTRB(20, 4, 20, 0),
          minVerticalPadding: 2,
          leading: Icon(
            provider.icon ?? Symbols.watch_sharp,
            color: statusIconColor,
          ),
          title: Text(provider.displayName),
          subtitle: statusSubtitle,
          onTap: (needsReauth || provider.id == 'polar') && !busy
              ? onConnect
              : null,
          trailing: trailingWidget,
        ),
        ?reconnectAction,
        Padding(
          padding: const EdgeInsets.fromLTRB(60, 2, 20, 10),
          child: Material(
            color: backfillEnabled ? AppColors.blueSoft : AppColors.background,
            borderRadius: BorderRadius.circular(12),
            child: InkWell(
              borderRadius: BorderRadius.circular(12),
              onTap: backfillEnabled && !busy ? onHistoricalSync : null,
              child: Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
                child: Row(
                  children: [
                    Icon(
                      Symbols.history_sharp,
                      size: 18,
                      color: backfillEnabled
                          ? AppColors.blue
                          : AppColors.textMuted,
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'Send historical data',
                            style: Theme.of(context).textTheme.bodyMedium
                                ?.copyWith(
                                  fontWeight: FontWeight.w600,
                                  color: backfillEnabled
                                      ? AppColors.text
                                      : AppColors.textMuted,
                                ),
                          ),
                          Text(
                            !backfillEnabled
                                ? (connectionEnabled
                                    ? 'Disabled, requires other server tier'
                                    : '${provider.displayName} is currently unavailable.')
                                : hasHistoricalPermission
                                ? 'Request past ${provider.name} data'
                                : 'Requires historical export permission',
                            style: Theme.of(context).textTheme.bodySmall
                                ?.copyWith(color: AppColors.textMuted),
                          ),
                        ],
                      ),
                    ),
                    if (backfillEnabled)
                      const Icon(
                        Symbols.chevron_right_sharp,
                        size: 18,
                        color: AppColors.blue,
                      ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ],
    );
  }
}
