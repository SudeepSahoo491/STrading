/// The SELL tab root (UI_SPEC §7 "Sell hub"; screen spec §6.1): start a new listing,
/// My listings, My products (drafts and products in moderation), Payment destinations
/// and a short "How selling works".
///
/// The seller's order that needs action appears from the server's `next_action`; nothing is
/// derived from order statuses here.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/network/connectivity.dart';
import '../../../design/design.dart';
import '../../shared/account_scope.dart';
import '../../shared/screen_parts.dart';
import '../application/sell_providers.dart';
import 'sell_widgets.dart';

class SellHubPage extends ConsumerWidget {
  const SellHubPage({super.key});

  static const List<String> howItWorks = [
    'Choose the product type, name it and describe it.',
    'Upload the file. The server checks it before anyone can buy it.',
    'Declare your rights to sell it, with evidence for a licensed resale.',
    'Submit it for moderation. You are notified when it is approved.',
    'Set the price within your maximum and choose where buyers pay you.',
    'Publish it. Buyers see it once the checks pass.',
  ];

  Future<void> _refresh(WidgetRef ref) async {
    final account = ref.read(signedInAccountProvider);
    if (sellBlockFor(account) == SellBlock.none) await ref.read(destinationsProvider.notifier).refresh();
  }

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    final offline = ref.watch(connectivityProvider) == ConnectivityStatus.offline;
    final account = ref.watch(signedInAccountProvider);
    final createBlock = sellBlockFor(account, create: true);
    final sellBlock = sellBlockFor(account);
    final side = sellSideMargin(context);
    return ClayScope(
      child: Scaffold(
        appBar: const StTabTopBar(title: 'Sell', messageBox: MessageBoxButton()),
        body: ReconnectRefresher(
          onReconnect: () => _refresh(ref),
          child: RefreshIndicator(
            onRefresh: () => _refresh(ref),
            child: ListView(
              physics: const AlwaysScrollableScrollPhysics(),
              padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
              children: [
                const OfflineBanner(),
                const ActiveOrderSlot(),
                if (offline)
                  StOfflineState(onRetry: () => _refresh(ref))
                else ...[
                  if (createBlock != SellBlock.none) SellBlockBanner(block: createBlock),
                  Semantics(
                    container: true,
                    header: true,
                    child: Text('Sell a digital product', style: AppType.titleL.copyWith(color: colors.textPrimary)),
                  ),
                  const SizedBox(height: Space.s1),
                  Para(
                    'List products you created, or ones your licence lets you resell.',
                    style: AppType.bodyM.copyWith(color: colors.textSecondary),
                  ),
                  const SizedBox(height: Space.s4),
                  StButton(
                    label: 'Start a new listing',
                    icon: Symbols.add_rounded,
                    expand: true,
                    onPressed: createBlock == SellBlock.none ? () => context.push(Routes.sellNew) : null,
                  ),
                  const SizedBox(height: Space.s6),
                  StCard(
                    padding: EdgeInsets.zero,
                    child: Column(
                      children: [
                        StListRow(
                          title: 'Sales and orders',
                          subtitle: 'Orders waiting for your evidence, and past sales',
                          leading: const StIconTile(icon: Symbols.receipt_long_rounded),
                          trailing: const Icon(Symbols.chevron_right_rounded),
                          onTap: () => context.go(Routes.mySales),
                        ),
                        const Divider(height: 1),
                        StListRow(
                          title: 'My listings',
                          subtitle: 'Prices, statuses, edits and cancellations',
                          leading: const StIconTile(icon: Symbols.storefront_rounded),
                          trailing: const Icon(Symbols.chevron_right_rounded),
                          onTap: () => context.push(Routes.sellListings),
                        ),
                        const Divider(height: 1),
                        StListRow(
                          title: 'My products',
                          subtitle: 'Drafts, moderation and approved products',
                          leading: const StIconTile(icon: Symbols.inventory_2_rounded),
                          trailing: const Icon(Symbols.chevron_right_rounded),
                          onTap: () => context.push(Routes.sellProducts),
                        ),
                        const Divider(height: 1),
                        _DestinationsRow(enabled: sellBlock == SellBlock.none),
                      ],
                    ),
                  ),
                  const SizedBox(height: Space.s3),
                  Align(
                    alignment: Alignment.centerLeft,
                    child: StButton.text(
                      label: 'How selling works',
                      icon: Symbols.help_rounded,
                      onPressed: () => showStBottomSheet<void>(
                        context,
                        title: 'How selling works',
                        builder: (sheetContext) => _HowItWorks(onClose: () => Navigator.of(sheetContext).pop()),
                      ),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// "Payment destinations" with the server's count and any unavailable destination.
class _DestinationsRow extends ConsumerWidget {
  const _DestinationsRow({required this.enabled});

  final bool enabled;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    String subtitle = 'Bank account, UPI or QR code';
    if (enabled) {
      final list = ref.watch(destinationsProvider).value;
      if (list != null) {
        final unavailable = list.items.where((d) => d.isUnavailable).length;
        subtitle = [
          list.items.length == 1 ? '1 saved' : '${list.items.length} saved',
          if (unavailable > 0) '$unavailable unavailable',
        ].join(' · ');
      }
    }
    return StListRow(
      title: 'Payment destinations',
      subtitle: subtitle,
      leading: const StIconTile(icon: Symbols.account_balance_rounded),
      trailing: const Icon(Symbols.chevron_right_rounded),
      onTap: () => context.push(Routes.sellDestinations),
    );
  }
}

class _HowItWorks extends StatelessWidget {
  const _HowItWorks({required this.onClose});

  final VoidCallback onClose;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    return Flexible(
      child: SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            for (var i = 0; i < SellHubPage.howItWorks.length; i++)
              Padding(
                padding: const EdgeInsets.only(bottom: Space.s3),
                child: Para(
                  '${i + 1}. ${SellHubPage.howItWorks[i]}',
                  style: AppType.bodyM.copyWith(color: colors.textPrimary),
                ),
              ),
            const SizedBox(height: Space.s2),
            StButton.secondary(label: 'Close', onPressed: onClose),
          ],
        ),
      ),
    );
  }
}
