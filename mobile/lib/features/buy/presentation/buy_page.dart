/// BUY discovery (UI_SPEC §5; screen spec §4.1): the search bar (product title, owner
/// D-124), the three price bands the server serves (single select, no "All" chip,
/// D-049), the sort control and the product cards. The server searches, filters and
/// sorts; the app never filters locally. Owner D-155 (change request #23): while BUY is on
/// screen and scrolled near the top it refreshes itself every 30 seconds, so a listing another
/// buyer locked leaves the list without a manual refresh.
library;

import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/network/connectivity.dart';
import '../../../design/design.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../../shared/screen_parts.dart';
import '../../shared/status_display.dart';
import '../application/buy_providers.dart';
import '../data/buy_models.dart';
import '../domain/product_type.dart';
import 'listing_preview.dart';

class BuyPage extends ConsumerStatefulWidget {
  const BuyPage({super.key});

  /// How often BUY refreshes itself while visible (D-155).
  static const Duration autoRefreshEvery = Duration(seconds: 30);

  @override
  ConsumerState<BuyPage> createState() => _BuyPageState();
}

class _BuyPageState extends ConsumerState<BuyPage> {
  final ScrollController _scroll = ScrollController();
  Timer? _autoRefresh;

  @override
  void initState() {
    super.initState();
    _autoRefresh = Timer.periodic(BuyPage.autoRefreshEvery, (_) => _tick());
  }

  @override
  void dispose() {
    _autoRefresh?.cancel();
    _scroll.dispose();
    super.dispose();
  }

  /// Only when BUY is the visible tab, near the top (a refresh replaces the loaded pages) and
  /// online; a manual pull-to-refresh always works.
  void _tick() {
    if (!mounted || !TickerMode.of(context) || ModalRoute.of(context)?.isCurrent == false) return;
    if (_scroll.hasClients && _scroll.offset > 400) return;
    if (ref.read(connectivityProvider) == ConnectivityStatus.offline) return;
    if (ref.read(discoveryProvider).loadingMore) return;
    unawaited(_refresh(ref));
  }

  Future<void> _refresh(WidgetRef ref) => ref.read(discoveryProvider.notifier).refresh();

  @override
  Widget build(BuildContext context) {
    final offline = ref.watch(connectivityProvider) == ConnectivityStatus.offline;
    final block = buyBlockFor(ref.watch(signedInAccountProvider));
    final width = MediaQuery.sizeOf(context).width;
    final side = math.max(Space.pageMargin(width), (width - 640) / 2);
    return ClayScope(
      child: Scaffold(
        appBar: const StTabTopBar(title: 'Buy', messageBox: MessageBoxButton()),
        body: ReconnectRefresher(
          onReconnect: () => _refresh(ref),
          child: RefreshIndicator(
            onRefresh: () => _refresh(ref),
            child: NotificationListener<ScrollNotification>(
              onNotification: (notification) => nearEnd(notification, ref.read(discoveryProvider.notifier).loadMore),
              child: CustomScrollView(
                controller: _scroll,
                physics: const AlwaysScrollableScrollPhysics(),
                slivers: [
                  SliverPadding(
                    padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
                    sliver: SliverList(
                      delegate: SliverChildListDelegate([
                        const OfflineBanner(),
                        if (offline)
                          StOfflineState(onRetry: () => _refresh(ref))
                        else ...[
                          const ActiveOrderSlot(),
                          if (block != BuyBlock.none) _BuyBlockBanner(block: block),
                          const DiscoverySearchBar(),
                          const SizedBox(height: Space.s3),
                          const _DiscoveryControls(),
                          const SizedBox(height: Space.s3),
                          _DiscoveryResults(canBuy: block == BuyBlock.none),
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

/// The compact banner while buying is blocked (state spec §2 CAPABILITY OFF, §3).
class _BuyBlockBanner extends ConsumerWidget {
  const _BuyBlockBanner({required this.block});

  final BuyBlock block;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final restricted = block == BuyBlock.restricted;
    return Padding(
      padding: const EdgeInsets.only(bottom: Space.s3),
      child: StBanner(
        family: restricted ? StatusFamily.restricted : StatusFamily.info,
        icon: restricted ? Symbols.lock_rounded : Symbols.info_rounded,
        message: BuyBlockText.of(block)!,
        action: block == BuyBlock.termsRequired
            ? StButton.text(label: 'Review terms', onPressed: () => context.go(Routes.terms))
            : null,
      ),
    );
  }
}

/// The search bar (owner D-124): searches product titles on the server after a short
/// pause in typing, or at once on the keyboard's search key. Fewer than two letters show
/// every product again.
class DiscoverySearchBar extends ConsumerStatefulWidget {
  const DiscoverySearchBar({super.key});

  static const Duration debounce = Duration(milliseconds: 450);
  static const String hint = 'Search products';

  @override
  ConsumerState<DiscoverySearchBar> createState() => _DiscoverySearchBarState();
}

class _DiscoverySearchBarState extends ConsumerState<DiscoverySearchBar> {
  late final TextEditingController _controller = TextEditingController(
    text: ref.read(discoveryQueryProvider).search ?? '',
  );
  Timer? _timer;

  void _changed(String text) {
    setState(() {}); // shows or hides the clear button
    _timer?.cancel();
    _timer = Timer(DiscoverySearchBar.debounce, () => _apply(text));
  }

  void _apply(String text) {
    _timer?.cancel();
    if (mounted) ref.read(discoveryQueryProvider.notifier).search(text);
  }

  void _clear() {
    _controller.clear();
    _apply('');
    setState(() {});
  }

  @override
  void dispose() {
    _timer?.cancel();
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final border = OutlineInputBorder(
      borderRadius: Radii.pill,
      borderSide: BorderSide(color: colors.hairline),
    );
    return TextField(
      controller: _controller,
      onChanged: _changed,
      onSubmitted: _apply,
      textInputAction: TextInputAction.search,
      maxLength: DiscoveryQuery.maxSearch,
      style: AppType.bodyL.copyWith(color: colors.textPrimary),
      decoration: InputDecoration(
        hintText: DiscoverySearchBar.hint,
        hintStyle: AppType.bodyL.copyWith(color: colors.textTertiary),
        counterText: '',
        filled: true,
        fillColor: colors.surface,
        isDense: true,
        contentPadding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s3),
        prefixIcon: Icon(Symbols.search_rounded, color: colors.textSecondary),
        suffixIcon: _controller.text.isEmpty
            ? null
            : IconButton(
                tooltip: 'Clear search',
                onPressed: _clear,
                icon: Icon(Symbols.close_rounded, color: colors.textSecondary),
              ),
        border: border,
        enabledBorder: border,
        focusedBorder: OutlineInputBorder(
          borderRadius: Radii.pill,
          borderSide: BorderSide(color: colors.focusRing, width: 1.5),
        ),
      ),
    );
  }
}

class _DiscoveryControls extends ConsumerWidget {
  const _DiscoveryControls();

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final query = ref.watch(discoveryQueryProvider);
    final bands = ref.watch(discoveryProvider.select((state) => state.meta?.bands)) ?? const <PriceBand>[];
    final notifier = ref.read(discoveryQueryProvider.notifier);
    return Row(
      children: [
        Expanded(
          child: SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Row(
              children: [
                for (var i = 0; i < bands.length; i++) ...[
                  if (i > 0) const SizedBox(width: Space.s3),
                  StFilterChip(
                    label: bands[i].label,
                    selected: query.bandId == bands[i].bandId,
                    onSelected: (_) => notifier.toggleBand(bands[i].bandId),
                  ),
                ],
              ],
            ),
          ),
        ),
        const SizedBox(width: Space.s2),
        StButton.text(
          label: query.sort.label,
          icon: Symbols.swap_vert_rounded,
          semanticLabel: 'Sort: ${query.sort.label}',
          onPressed: () => _showSortSheet(context, ref),
        ),
      ],
    );
  }

  Future<void> _showSortSheet(BuildContext context, WidgetRef ref) => showStBottomSheet<void>(
    context,
    title: 'Sort',
    builder: (sheetContext) => Consumer(
      builder: (context, ref, _) {
        final current = ref.watch(discoveryQueryProvider).sort;
        return Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            for (final sort in DiscoverySort.values)
              StRadioRow(
                label: sort.label,
                selected: sort == current,
                onTap: () {
                  ref.read(discoveryQueryProvider.notifier).sortBy(sort);
                  Navigator.of(sheetContext).pop();
                },
              ),
          ],
        );
      },
    ),
  );
}

class _DiscoveryResults extends ConsumerWidget {
  const _DiscoveryResults({required this.canBuy});

  final bool canBuy;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(discoveryProvider);
    final notifier = ref.read(discoveryProvider.notifier);
    final failure = state.failure;
    if (state.phase == LoadPhase.failed && failure != null) {
      return FailureText.isOffline(failure)
          ? StOfflineState(onRetry: notifier.refresh)
          : StErrorState(onRetry: notifier.refresh, message: FailureText.of(failure));
    }
    if (state.phase == LoadPhase.loading) {
      return const DelayedSkeleton(child: SkeletonRows(tileSize: 88));
    }
    if (state.isEmpty) {
      final query = ref.watch(discoveryQueryProvider);
      final filtered = query.bandId != null;
      if (query.search != null) {
        return StStateBlock(
          motif: SpotMotif.shelf,
          title: 'No products match "${query.search}"',
          message: filtered ? 'Try another name or price range.' : 'Try another product name.',
        );
      }
      return StStateBlock(
        motif: SpotMotif.shelf,
        title: filtered ? 'No products in this range' : 'No products yet',
        message: filtered ? 'Try another price range.' : 'Products appear here when sellers publish them.',
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final card in state.items) ...[
          ListingCardView(card: card, canBuy: canBuy),
          const SizedBox(height: Space.s3),
        ],
        LoadMoreRow(loading: state.loadingMore, failed: state.moreFailure != null, onRetry: notifier.loadMore),
      ],
    );
  }
}

/// One discovery card. "Buy" opens the product detail with the confirmation sheet, so
/// the sheet always shows the server's current answer for the listing.
class ListingCardView extends StatelessWidget {
  const ListingCardView({required this.card, required this.canBuy, super.key});

  final ListingCard card;
  final bool canBuy;

  @override
  Widget build(BuildContext context) {
    final type = productTypeDisplay(card.productType);
    return StMediaRowCard(
      preview: ListingPreview(url: card.previewUrl, productType: card.productType),
      title: card.title,
      typeLabel: type.label,
      licenceLabel: card.licence.indicator,
      licenceIcon: card.licence.indicatorIcon,
      price: card.price.display,
      rewardText: card.purchaseReward.label,
      onOpen: () => context.push(Routes.listing(card.listingId)),
      onBuy: canBuy ? () => context.push(Routes.listing(card.listingId, confirm: true)) : null,
    );
  }
}
