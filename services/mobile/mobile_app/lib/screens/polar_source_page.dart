import 'dart:async';

import 'package:flutter/material.dart';
import '../services/cloud_connector_service.dart';
import '../services/polar_band_sync.dart';
import '../state/app_state.dart';
import '../widgets/polar_device_entry.dart';

class PolarSourceLink extends StatelessWidget {
  const PolarSourceLink({super.key, required this.state, this.compact = false});

  final AppState state;
  final bool compact;

  static Future<void> open(BuildContext context, AppState state) =>
      Navigator.of(context).push<void>(
        MaterialPageRoute(
          builder: (_) => PolarSourcePage(state: state, token: state.deviceId),
        ),
      );

  @override
  Widget build(BuildContext context) {
    if (compact) {
      return OutlinedButton.icon(
        onPressed: () => open(context, state),
        icon: const Icon(Icons.watch_outlined),
        label: const Text('Polar data source'),
      );
    }
    return ListTile(
      leading: const Icon(Icons.watch_outlined),
      title: const Text('Polar'),
      subtitle: const Text('Direct Bluetooth or Polar Flow'),
      trailing: const Icon(Icons.chevron_right),
      onTap: () => open(context, state),
    );
  }
}

class PolarSourcePage extends StatefulWidget {
  const PolarSourcePage({super.key, required this.state, required this.token});
  final AppState state;
  final String token;

  @override
  State<PolarSourcePage> createState() => _PolarSourcePageState();
}

class _PolarSourcePageState extends State<PolarSourcePage>
    with WidgetsBindingObserver {
  PolarSource? source;
  bool busy = false;
  bool refreshRequested = false;
  String? message;
  bool get sameCase =>
      widget.token == widget.state.deviceId && !widget.state.isCodeUnusable;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    widget.state.oauthCallbackCount.addListener(refresh);
    unawaited(refresh());
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) unawaited(refresh());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    widget.state.oauthCallbackCount.removeListener(refresh);
    super.dispose();
  }

  Future<void> refresh() async {
    if (busy) {
      refreshRequested = true;
      return;
    }
    await perform();
  }

  Future<void> perform([Future<String?> Function()? operation]) async {
    if (busy) return;
    setState(() {
      busy = true;
      message = null;
    });
    String? detail;
    try {
      if (!sameCase) throw StateError('Reopen Polar from your current study.');
      detail = await operation?.call();
    } catch (error) {
      detail = error.toString();
    }
    PolarSource? confirmed;
    try {
      if (sameCase) {
        confirmed = await widget.state.polarSource();
        if (sameCase &&
            (confirmed.mode == PolarMode.flow ||
                    confirmed.mode == PolarMode.disconnecting) !=
                widget.state.isCloudConnected('polar')) {
          await widget.state.refreshCloudStatus('polar');
        }
      }
    } catch (_) {
      detail ??=
          'Could not check your Polar source. Reconnect to the study server and refresh.';
    }
    if (!mounted) return;
    setState(() {
      source = sameCase ? confirmed : null;
      message = sameCase
          ? detail
          : 'Your study link changed. Reopen Polar from Account.';
      busy = false;
    });
    if (refreshRequested) {
      refreshRequested = false;
      await refresh();
    }
  }

  Future<void> disconnect(PolarSource current) async {
    final flow =
        current.mode == PolarMode.flow ||
        current.mode == PolarMode.disconnecting;
    final pending = current.mode == PolarMode.pending;
    final action = pending ? 'Cancel sign-in' : 'Disconnect';
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(
          pending
              ? 'Cancel Polar sign-in?'
              : 'Disconnect ${flow ? 'Polar Flow' : 'direct Bluetooth'}?',
        ),
        content: Text(
          flow
              ? 'Future Polar Flow imports for this study will stop. Previously shared readings stay in the study.'
              : pending
              ? 'This sign-in link will no longer connect your Polar account.'
              : 'Wearables will stop sharing from the band. Previously shared readings stay in the study.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Keep current source'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(action),
          ),
        ],
      ),
    );
    if (!mounted || ok != true) return;
    await perform(() async {
      if (flow) {
        final result = await widget.state.disconnectCloud('polar');
        if (!result.serverDisconnected) {
          throw StateError(
            'Flow is still linked. Verify your study code and retry.',
          );
        }
      } else {
        await widget.state.polarSource(method: 'DELETE', releaseId: current.id);
        if (!pending) await PolarBandSync.disable(widget.token);
      }
      return null;
    });
  }

  Future<void> importDay() async {
    final today = DateTime.now();
    final day = await showDatePicker(
      context: context,
      initialDate: today,
      firstDate: DateTime(2017),
      lastDate: today,
      helpText: 'Import a day from Polar Flow',
    );
    if (!mounted || day == null) return;
    await perform(() async {
      final count = await widget.state.importPolarDay(day);
      return count == 0
          ? 'No readings available for this day.'
          : '$count readings sent for processing.';
    });
  }

  @override
  Widget build(BuildContext context) {
    final current = source;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Polar data source'),
        actions: [
          IconButton(
            onPressed: busy ? null : refresh,
            icon: const Icon(Icons.refresh),
            tooltip: 'Refresh source',
          ),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (busy) const LinearProgressIndicator(),
          if (message != null)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 12),
              child: Text(message!),
            ),
          if (!busy && current != null) ...[
            if (current.mode == PolarMode.none) ...[
              const Text(
                'Choose how to share Polar readings with this study. You can switch later.',
              ),
              ListTile(
                leading: const Icon(Icons.bluetooth),
                title: const Text('Use direct Bluetooth'),
                subtitle: const Text(
                  'Pair the band with Wearables. You choose which measurements to share.',
                ),
                onTap: () => perform(() async {
                  await widget.state.polarSource(method: 'PUT');
                  return null;
                }),
              ),
              ListTile(
                leading: const Icon(Icons.cloud_outlined),
                title: const Text('Connect Polar Flow'),
                subtitle: const Text(
                  'Use readings synced to your Polar account.',
                ),
                onTap: () => perform(() async {
                  final opened = await widget.state.startCloudConnect('polar');
                  return opened ? null : 'Could not open Polar sign-in.';
                }),
              ),
            ] else ...[
              Text(switch (current.mode) {
                PolarMode.bluetooth => 'Selected source · Direct Bluetooth',
                PolarMode.flow => 'Selected source · Polar Flow',
                PolarMode.disconnecting =>
                  'Flow sharing paused · Retry disconnect',
                _ => 'Waiting for Polar Flow sign-in',
              }, style: Theme.of(context).textTheme.titleMedium),
              if (current.mode == PolarMode.bluetooth)
                PolarDeviceEntry(token: widget.token, selectionId: current.id!),
              if (current.mode == PolarMode.flow)
                ListTile(
                  leading: const Icon(Icons.calendar_today),
                  title: const Text('Import a day from Polar Flow'),
                  onTap: importDay,
                ),
              if (current.mode == PolarMode.pending)
                const Text('Finish sign-in in the browser, then return here.'),
              OutlinedButton(
                onPressed: () => disconnect(current),
                child: Text(
                  current.mode == PolarMode.pending
                      ? 'Cancel sign-in'
                      : 'Disconnect source',
                ),
              ),
            ],
          ],
        ],
      ),
    );
  }
}
