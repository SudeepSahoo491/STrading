/// Screen parts shared by the HOME and BUY tab roots (state spec §1, §2): the Message
/// Box button, the offline banner, the refresh when the connection returns, delayed
/// skeletons and the "load more" row.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../app/routes.dart';
import '../../core/network/connectivity.dart';
import '../../design/design.dart';
import '../messages/application/message_providers.dart';
import 'active_order.dart';

/// The top-right Message Box button on every tab (UI_SPEC §3), with the server's unread
/// count as the badge ("Message Box, 3 unread" for assistive technology).
class MessageBoxButton extends ConsumerWidget {
  const MessageBoxButton({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) => StFloatingIconButton(
    icon: Symbols.inbox_rounded,
    semanticLabel: 'Message Box',
    badgeCount: ref.watch(unreadCountProvider).value,
    onPressed: () => context.push(Routes.messageBox),
  );
}

/// "You're offline" under the top bar while the API is unreachable (state spec §2).
class OfflineBanner extends ConsumerWidget {
  const OfflineBanner({super.key});

  static const String text = "You're offline";

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    if (ref.watch(connectivityProvider) != ConnectivityStatus.offline) return const SizedBox.shrink();
    return const Padding(
      padding: EdgeInsets.only(bottom: Space.s3),
      child: StBanner(family: StatusFamily.info, icon: Symbols.cloud_off_rounded, message: text),
    );
  }
}

/// Runs [onReconnect] once when the connection returns (state spec §2: the banner
/// disappears and the visible screen refreshes once).
class ReconnectRefresher extends ConsumerWidget {
  const ReconnectRefresher({required this.onReconnect, required this.child, super.key});

  final VoidCallback onReconnect;
  final Widget child;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    ref.listen<ConnectivityStatus>(connectivityProvider, (previous, next) {
      if (previous == ConnectivityStatus.offline && next == ConnectivityStatus.online) onReconnect();
    });
    return child;
  }
}

/// INITIAL then LOADING (state spec §1): nothing for 300 ms, then the skeleton, so a
/// fast answer never flashes.
class DelayedSkeleton extends StatefulWidget {
  const DelayedSkeleton({required this.child, super.key});

  final Widget child;

  @override
  State<DelayedSkeleton> createState() => _DelayedSkeletonState();
}

class _DelayedSkeletonState extends State<DelayedSkeleton> {
  Timer? _timer;
  bool _visible = false;

  @override
  void initState() {
    super.initState();
    _timer = Timer(AppMotion.skeletonDelay, () {
      if (mounted) setState(() => _visible = true);
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Semantics(
    label: 'Loading',
    liveRegion: true,
    child: _visible ? widget.child : const SizedBox(height: Space.s12),
  );
}

/// Skeleton rows matching a list's layout.
class SkeletonRows extends StatelessWidget {
  const SkeletonRows({this.count = 4, this.tileSize = Sizes.iconTile, super.key});

  final int count;
  final double tileSize;

  @override
  Widget build(BuildContext context) => Column(
    children: [
      for (var i = 0; i < count; i++)
        Padding(
          padding: const EdgeInsets.symmetric(vertical: Space.s3),
          child: Row(
            children: [
              StSkeleton(width: tileSize, height: tileSize),
              const SizedBox(width: Space.s3),
              const Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    StSkeleton(width: 180, height: 14),
                    SizedBox(height: Space.s2),
                    StSkeleton(width: 110),
                  ],
                ),
              ),
            ],
          ),
        ),
    ],
  );
}

/// The end of a paged list (state spec §1): a row skeleton while the next page loads,
/// or "Couldn't load more · Retry" when it failed; the list itself stays.
class LoadMoreRow extends StatelessWidget {
  const LoadMoreRow({required this.loading, required this.failed, required this.onRetry, super.key});

  final bool loading;
  final bool failed;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    if (failed) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: Space.s2),
        child: Row(
          children: [
            Expanded(
              child: Text("Couldn't load more", style: AppType.bodyM.copyWith(color: colors.textSecondary)),
            ),
            StButton.text(label: 'Retry', onPressed: onRetry),
          ],
        ),
      );
    }
    if (loading) return const SkeletonRows(count: 1);
    return const SizedBox.shrink();
  }
}

/// Calls [onEnd] when a scroll view nears its end (infinite scroll with the server
/// cursor, UI_SPEC §5).
bool nearEnd(ScrollNotification notification, VoidCallback onEnd) {
  final metrics = notification.metrics;
  if (metrics.axis == Axis.vertical && metrics.extentAfter < 480) onEnd();
  return false;
}

/// The active-order strip slot on HOME and BUY: shown only when the server reports an
/// order that needs the user's action (C-12).
class ActiveOrderSlot extends ConsumerStatefulWidget {
  const ActiveOrderSlot({super.key});

  /// How often an open tab looks for an order that needs the user, so a seller sees a buyer's
  /// evidence without pulling to refresh. Within the D-086 read limit.
  static const Duration checkEvery = Duration(seconds: 30);

  @override
  ConsumerState<ActiveOrderSlot> createState() => _ActiveOrderSlotState();
}

class _ActiveOrderSlotState extends ConsumerState<ActiveOrderSlot> {
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _timer = Timer.periodic(ActiveOrderSlot.checkEvery, (_) => ref.invalidate(activeOrderProvider));
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final order = ref.watch(activeOrderProvider).value;
    if (order == null) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(bottom: Space.s4),
      child: StActiveOrderStrip(
        title: order.title,
        action: nextActionText(order.nextAction),
        amount: order.amount,
        onTap: () => context.push(Routes.order(order.orderId)),
      ),
    );
  }
}
