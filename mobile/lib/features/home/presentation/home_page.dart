/// HOME (UI_SPEC §4; screen spec §3): the identity block, the Total Purchase Rewards
/// card and the Bought · Sold · Listed sections. Every value is the server's.
///
/// * Remaining selling capacity never appears here (D-065); no endpoint used here
///   returns it.
/// * Bought rows show the licence and the server's resale answer; Sold rows show the
///   settlement status. "Sell this item" itself lives in Owned Things (UI_SPEC §7).
/// * The active-order strip appears only from the server's `next_action` (D-4).
library;

import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/connectivity.dart';
import '../../../design/design.dart';
import '../../sell/data/sell_models.dart' show OfferedLicence;
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../../shared/screen_parts.dart';
import '../../shared/status_display.dart';
import '../../support/presentation/tutorial_overlay.dart';
import '../application/home_providers.dart';
import '../data/home_models.dart';

enum HomeSection { bought, sold, listed }

class HomePage extends ConsumerStatefulWidget {
  const HomePage({super.key});

  @override
  ConsumerState<HomePage> createState() => _HomePageState();
}

class _HomePageState extends ConsumerState<HomePage> {
  HomeSection _section = HomeSection.bought;

  Future<void> _refreshSection(HomeSection section) => switch (section) {
    HomeSection.bought => ref.read(homeOrdersProvider(OrderRole.buyer).notifier).refresh(),
    HomeSection.sold => ref.read(homeOrdersProvider(OrderRole.seller).notifier).refresh(),
    HomeSection.listed => ref.read(myListingsProvider.notifier).refresh(),
  };

  Future<void> _refreshAll() async {
    await Future.wait([
      refreshAccount(ref),
      ref.read(rewardSummaryProvider.notifier).refresh(),
      _refreshSection(_section),
    ]);
  }

  void _loadMore() {
    switch (_section) {
      case HomeSection.bought:
        ref.read(homeOrdersProvider(OrderRole.buyer).notifier).loadMore();
      case HomeSection.sold:
        ref.read(homeOrdersProvider(OrderRole.seller).notifier).loadMore();
      case HomeSection.listed:
        ref.read(myListingsProvider.notifier).loadMore();
    }
  }

  Future<void> _copyUid(String uid) async {
    await Clipboard.setData(ClipboardData(text: uid));
    if (mounted) showStSnackbar(context, 'UID copied');
  }

  @override
  Widget build(BuildContext context) {
    final account = ref.watch(signedInAccountProvider);
    final offline = ref.watch(connectivityProvider) == ConnectivityStatus.offline;
    final width = MediaQuery.sizeOf(context).width;
    final side = math.max(Space.pageMargin(width), (width - 640) / 2);
    return ClayScope(
      child: Scaffold(
        appBar: account == null
            ? const StTabTopBar(title: 'Home', messageBox: MessageBoxButton())
            : StIdentityTopBar(
                username: account.username,
                uid: account.publicId,
                phoneLast4: account.phoneLast4,
                height: StIdentityTopBar.heightFor(context),
                messageBox: const MessageBoxButton(),
                onCopyUid: () => _copyUid(account.publicId),
              ),
        // D-155: the floating Tutorial button (nothing when there is no tutorial to show).
        floatingActionButton: offline ? null : const TutorialFab(),
        body: ReconnectRefresher(
          onReconnect: _refreshAll,
          child: RefreshIndicator(
            onRefresh: _refreshAll,
            child: NotificationListener<ScrollNotification>(
              onNotification: (notification) => nearEnd(notification, _loadMore),
              child: CustomScrollView(
                physics: const AlwaysScrollableScrollPhysics(),
                slivers: [
                  SliverPadding(
                    padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
                    sliver: SliverList(
                      delegate: SliverChildListDelegate([
                        const OfflineBanner(),
                        if (offline)
                          StOfflineState(onRetry: _refreshAll)
                        else ...[
                          const ActiveOrderSlot(),
                          const _RewardSection(),
                          const SizedBox(height: Space.s6),
                          StSegmentedTabs(
                            labels: const ['Bought', 'Sold', 'Listed'],
                            selectedIndex: _section.index,
                            onChanged: (index) => setState(() => _section = HomeSection.values[index]),
                          ),
                          const SizedBox(height: Space.s4),
                          switch (_section) {
                            HomeSection.bought => const _OrdersSection(role: OrderRole.buyer),
                            HomeSection.sold => const _OrdersSection(role: OrderRole.seller),
                            HomeSection.listed => const _ListingsSection(),
                          },
                        ],
                      ]),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _RewardSection extends ConsumerWidget {
  const _RewardSection();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final rewards = ref.watch(rewardSummaryProvider);
    final value = rewards.value;
    if (value != null && rewards.phase != LoadPhase.failed) {
      return StRewardCard(display: value.totalPurchaseRewards.display);
    }
    if (rewards.phase == LoadPhase.failed) {
      final colors = AppColors.of(context);
      return StCard(
        child: Row(
          children: [
            Expanded(
              child: Text("Couldn't load your rewards", style: AppType.bodyM.copyWith(color: colors.textSecondary)),
            ),
            StButton.text(label: 'Retry', onPressed: ref.read(rewardSummaryProvider.notifier).refresh),
          ],
        ),
      );
    }
    return const DelayedSkeleton(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          StSkeleton(width: 140, height: 14),
          SizedBox(height: Space.s2),
          StSkeleton(width: 120, height: 28),
        ],
      ),
    );
  }
}

class _OrdersSection extends ConsumerWidget {
  const _OrdersSection({required this.role});

  final OrderRole role;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(homeOrdersProvider(role));
    final notifier = ref.read(homeOrdersProvider(role).notifier);
    final reducedMotion = AppMotion.reduced(context);
    final bought = role == OrderRole.buyer;
    return _SectionBody(
      state: state,
      onRetry: notifier.refresh,
      onLoadMore: notifier.loadMore,
      empty: bought
          ? StStateBlock(
              motif: SpotMotif.seal,
              title: 'No purchases yet — explore BUY',
              message: 'Products you buy appear here.',
              action: StButton.secondary(label: 'Explore Buy', onPressed: () => context.go(Routes.buy)),
            )
          : const StStateBlock(motif: SpotMotif.tag, title: 'No sales yet', message: 'Products you sell appear here.'),
      rows: [
        for (final order in state.items)
          HomeRecordRow(
            icon: bought ? Symbols.shopping_bag_rounded : Symbols.sell_rounded,
            title: order.title,
            amount: order.amount.display,
            amountLabel: bought ? 'Purchase price' : 'Sale price',
            date: formatDate(order.createdAt),
            status: orderStatusPill(order.status, buyer: bought, reducedMotion: reducedMotion),
            detail: bought ? boughtDetail(order) : soldDetail(order),
            onTap: () => context.push(Routes.order(order.orderId)),
          ),
      ],
    );
  }
}

class _ListingsSection extends ConsumerWidget {
  const _ListingsSection();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(myListingsProvider);
    final notifier = ref.read(myListingsProvider.notifier);
    return _SectionBody(
      state: state,
      onRetry: notifier.refresh,
      onLoadMore: notifier.loadMore,
      empty: const StStateBlock(
        motif: SpotMotif.tag,
        title: 'No listings yet',
        message: 'Products you list for sale appear here.',
      ),
      rows: [
        for (final listing in state.items)
          HomeRecordRow(
            icon: Symbols.storefront_rounded,
            title: listing.title,
            amount: listing.price.display,
            amountLabel: 'Asking price',
            date: formatDate(listing.createdAt),
            status: listingStatusPill(listing.status),
          ),
      ],
    );
  }
}

/// The async pattern of one section (state spec §1): skeleton, error or offline with
/// Retry, the empty state, or the rows in one subtle-clay list group.
class _SectionBody extends StatelessWidget {
  const _SectionBody({
    required this.state,
    required this.onRetry,
    required this.onLoadMore,
    required this.empty,
    required this.rows,
  });

  final PagedState<Object?, Null> state;
  final VoidCallback onRetry;
  final VoidCallback onLoadMore;
  final Widget empty;
  final List<Widget> rows;

  @override
  Widget build(BuildContext context) {
    final failure = state.failure;
    if (state.phase == LoadPhase.failed && failure != null) {
      return FailureText.isOffline(failure)
          ? StOfflineState(onRetry: onRetry)
          : StErrorState(onRetry: onRetry, message: FailureText.of(failure));
    }
    if (state.phase == LoadPhase.loading) return const DelayedSkeleton(child: SkeletonRows());
    if (state.isEmpty) return empty;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        StCard(
          padding: EdgeInsets.zero,
          child: Column(
            children: [
              for (var i = 0; i < rows.length; i++) ...[
                if (i > 0) const Divider(indent: Space.s4, endIndent: Space.s4),
                rows[i],
              ],
            ],
          ),
        ),
        LoadMoreRow(loading: state.loadingMore, failed: state.moreFailure != null, onRetry: onLoadMore),
      ],
    );
  }
}

/// A flat record row: neutral tile, title, date and status pill, and the amount (money)
/// on the right; under large text the amount moves under the title.
/// "Personal use, resellable · Resale eligible": both from the server's order row.
String? boughtDetail(OrderSummary order) {
  final code = order.licenceTypeCode;
  if (code == null) return null;
  final licence = OfferedLicence.of(code)?.label ?? code;
  return order.resaleEligible == true ? '$licence · Resale eligible' : licence;
}

String? soldDetail(OrderSummary order) {
  final status = order.settlementStatus;
  if (status == null) return null;
  return 'Settlement: ${status.replaceAll('_', ' ').toLowerCase()}';
}

class HomeRecordRow extends StatelessWidget {
  const HomeRecordRow({
    required this.icon,
    required this.title,
    required this.amount,
    required this.amountLabel,
    required this.date,
    required this.status,
    this.detail,
    this.onTap,
    super.key,
  });

  final IconData icon;
  final String title;

  /// The server's display string.
  final String amount;
  final String amountLabel;
  final String date;
  final PillSpec status;

  /// One more line under the date: the licence, or the settlement status.
  final String? detail;

  /// Opens the record, when it has a page of its own.
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final stack = stacksAtTextScale(context);
    final money = MoneyAmount(display: amount);
    final details = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(title, style: AppType.titleS.copyWith(color: colors.textPrimary)),
        const SizedBox(height: 2),
        Text(date, style: AppType.caption.copyWith(color: colors.textTertiary)),
        if (detail != null) Text(detail!, style: AppType.caption.copyWith(color: colors.textTertiary)),
        const SizedBox(height: Space.s1),
        status.pill(),
        if (stack) ...[const SizedBox(height: Space.s2), money],
      ],
    );
    return Semantics(
      container: true,
      button: onTap != null,
      label: '$title, $amountLabel $amount, $date, ${detail == null ? '' : '$detail, '}${status.label}',
      onTap: onTap,
      excludeSemantics: true,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              StIconTile(icon: icon),
              const SizedBox(width: Space.s3),
              Expanded(child: details),
              if (!stack) ...[const SizedBox(width: Space.s3), money],
            ],
          ),
        ),
      ),
    );
  }
}
