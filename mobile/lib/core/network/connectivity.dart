/// Offline detection (UI_SPEC §3; D-071). The API client reports every outcome:
/// a network failure means offline, any HTTP response means online. Offline screens
/// and the "You're offline" banner read this state; Owned Things content never opens
/// offline in V1.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

enum ConnectivityStatus { unknown, online, offline }

/// What the API client needs: a place to report reachability.
abstract interface class ReachabilityReporter {
  void reportReachable();

  void reportUnreachable();
}

class ConnectivityNotifier extends Notifier<ConnectivityStatus> implements ReachabilityReporter {
  @override
  ConnectivityStatus build() => ConnectivityStatus.unknown;

  @override
  void reportReachable() {
    if (state != ConnectivityStatus.online) state = ConnectivityStatus.online;
  }

  @override
  void reportUnreachable() {
    if (state != ConnectivityStatus.offline) state = ConnectivityStatus.offline;
  }
}

final connectivityProvider = NotifierProvider<ConnectivityNotifier, ConnectivityStatus>(ConnectivityNotifier.new);
