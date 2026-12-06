import 'package:flutter/material.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../data_view_page.dart';
import '../services/notification_service.dart';
import '../state/app_state.dart';
import 'home_page.dart';
import 'study_page.dart';

/// Root screen. Shows only the welcome flow until a study code is linked,
/// then a tab bar with Home, My data and Account.
class MainPage extends StatefulWidget {
  const MainPage({super.key, this.state});

  /// Injectable for tests; created on demand otherwise.
  final AppState? state;

  @override
  State<MainPage> createState() => _MainPageState();
}

class _MainPageState extends State<MainPage> {
  late final AppState _state = widget.state ?? AppState();
  int _tab = 0;

  @override
  void initState() {
    super.initState();
    if (!_state.loaded) _state.load();
    NotificationService.openedFromNotification.addListener(_onOpened);
    // The tap may have cold-started the app before this page existed.
    WidgetsBinding.instance.addPostFrameCallback((_) => _onOpened());
  }

  @override
  void dispose() {
    NotificationService.openedFromNotification.removeListener(_onOpened);
    if (widget.state == null) _state.dispose();
    super.dispose();
  }

  /// Opened from a notification: show Home, confirm, and resume sharing.
  Future<void> _onOpened() async {
    if (!NotificationService.consumePendingOpen() || !mounted) return;
    if (!_state.loaded) await _state.load();
    if (!mounted || !_state.isLinked) return;
    setState(() => _tab = 0);
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(
        content: Row(
          children: [
            Icon(Symbols.sync_sharp, color: Colors.white),
            SizedBox(width: 12),
            Expanded(
              child: Text('Welcome back. Your data transfer has resumed.'),
            ),
          ],
        ),
      ),
    );
    await _state.syncNow();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: _state,
      builder: (context, _) {
        final isWelcome = _state.loaded && !_state.isLinked;
        return Scaffold(
          body: IndexedStack(
            index: isWelcome ? 0 : _tab,
            children: [
              HomePage(state: _state),
              const DataViewPage(),
              StudyPage(state: _state),
            ],
          ),
          bottomNavigationBar: isWelcome
              ? null
              : DecoratedBox(
                  decoration: BoxDecoration(
                    border: Border(
                      top: BorderSide(color: Theme.of(context).dividerColor),
                    ),
                  ),
                  child: NavigationBar(
                    selectedIndex: _tab,
                    onDestinationSelected: (i) {
                      setState(() => _tab = i);
                      if (i == 0 || i == 2) {
                        _state.refreshCloudStatusesQuietly();
                      }
                    },
                    destinations: const [
                      NavigationDestination(
                        icon: Icon(Symbols.home_sharp),
                        label: 'Home',
                      ),
                      NavigationDestination(
                        icon: Icon(Symbols.insights_sharp),
                        label: 'My data',
                      ),
                      NavigationDestination(
                        icon: Icon(Symbols.badge_sharp),
                        label: 'Account',
                      ),
                    ],
                  ),
                ),
        );
      },
    );
  }
}
