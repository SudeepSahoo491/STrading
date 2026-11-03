/// My products (`GET /v1/me/products`): drafts to continue, products in moderation and
/// approved products ready to be listed. A listing can only be created for an approved
/// product with accepted rights, so this is where the wizard continues after
/// moderation (screen spec §6.2 steps 8–11). Every status is the server's.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/connectivity.dart';
import '../../../design/design.dart';
import '../../buy/domain/product_type.dart';
import '../../shared/loading.dart';
import '../../shared/screen_parts.dart';
import '../../shared/status_display.dart';
import '../application/sell_providers.dart';
import '../data/sell_models.dart';
import 'my_listings_page.dart' show popOrSell;
import 'product_wizard_page.dart' show productStatusPill;
import 'sell_widgets.dart';

class MyProductsPage extends ConsumerWidget {
  const MyProductsPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final offline = ref.watch(connectivityProvider) == ConnectivityStatus.offline;
    final state = ref.watch(myProductsProvider);
    final notifier = ref.read(myProductsProvider.notifier);
    final failure = state.failure;
    final side = sellSideMargin(context);
    return ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: 'My products',
          leadingIcon: Symbols.arrow_back_rounded,
          leadingLabel: 'Back',
          onLeading: () => popOrSell(context),
        ),
        body: ReconnectRefresher(
          onReconnect: notifier.refresh,
          child: RefreshIndicator(
            onRefresh: notifier.refresh,
            child: NotificationListener<ScrollNotification>(
              onNotification: (n) => nearEnd(n, notifier.loadMore),
              child: ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
                children: [
                  const OfflineBanner(),
                  if (offline)
                    StOfflineState(onRetry: notifier.refresh)
                  else if (state.phase == LoadPhase.failed && failure != null)
                    FailureText.isOffline(failure)
                        ? StOfflineState(onRetry: notifier.refresh)
                        : StErrorState(onRetry: notifier.refresh, message: FailureText.of(failure))
                  else if (state.phase == LoadPhase.loading)
                    const DelayedSkeleton(child: SkeletonRows())
                  else if (state.isEmpty)
                    StStateBlock(
                      motif: SpotMotif.shelf,
                      title: 'No products yet',
                      message: 'Products you create appear here.',
                      action: StButton.secondary(
                        label: 'Start a new listing',
                        onPressed: () => context.push(Routes.sellNew),
                      ),
                    )
                  else ...[
                    for (final item in state.items) _ProductRow(item: item),
                    LoadMoreRow(
                      loading: state.loadingMore,
                      failed: state.moreFailure != null,
                      onRetry: notifier.loadMore,
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _ProductRow extends StatelessWidget {
  const _ProductRow({required this.item});

  final ProductSummary item;

  /// What the row offers next, from the server's statuses only.
  String get _next => switch (item.status) {
    'DRAFT' => 'Continue',
    'APPROVED' => 'Create listing',
    _ => 'View',
  };

  @override
  Widget build(BuildContext context) {
    final type = productTypeDisplay(item.productType);
    final pill = productStatusPill(item.status, item.moderationStatus);
    return StListRow(
      title: item.title,
      subtitle: '${type.label} · ${formatDate(item.createdAt)} · $_next',
      leading: StIconTile(icon: type.icon),
      detail: Padding(
        padding: const EdgeInsets.only(top: Space.s1),
        child: pill.pill(),
      ),
      trailing: const Icon(Symbols.chevron_right_rounded),
      semanticLabel: '${item.title}, ${type.label}, ${pill.label}. $_next',
      onTap: () => context.push(
        item.status == 'APPROVED' ? Routes.sellCreateListing(item.productId) : Routes.sellProduct(item.productId),
      ),
    );
  }
}
