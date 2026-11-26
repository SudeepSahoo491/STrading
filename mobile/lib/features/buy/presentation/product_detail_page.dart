/// Product detail (UI_SPEC §5 product detail, §26; screen spec §4.2). Everything shown
/// is the server's listing detail: the preview, title, product type and version, the
/// price (money), the licence rights the listing returns, the Purchase Reward with the
/// mandatory disclaimer in full, the description, file information and reviews. There
/// is no seller identity (§42, D-052). The server decides availability: an unavailable
/// listing is "This item isn't available", and the seller's own listing cannot be
/// bought.
///
/// Not supplied by the contract, so not shown: pages or duration in the file
/// information, and the licence terms version on the confirmation sheet.
library;

import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/api_paths.dart';
import '../../../design/design.dart';
import '../../shared/account_scope.dart';
import '../../shared/loading.dart';
import '../../shared/screen_parts.dart';
import '../../shared/status_display.dart';
import '../application/buy_providers.dart';
import '../data/buy_models.dart';
import '../domain/product_type.dart';
import 'buy_confirmation_sheet.dart';
import 'listing_preview.dart';
import 'report_sheet.dart';

class ProductDetailPage extends ConsumerStatefulWidget {
  const ProductDetailPage({required this.listingId, this.openConfirmation = false, super.key});

  final String listingId;

  /// "Buy" on a discovery card: open the confirmation sheet once the detail loads.
  final bool openConfirmation;

  @override
  ConsumerState<ProductDetailPage> createState() => _ProductDetailPageState();
}

class _ProductDetailPageState extends ConsumerState<ProductDetailPage> {
  /// D-155 (change request #23): how often an open product page asks whether another buyer
  /// has locked it, so "Buy now" greys out by itself. The server's lock stays the protection.
  static const Duration lockCheckEvery = Duration(seconds: 5);

  bool _confirmationShown = false;
  bool _lockedByOther = false;
  Timer? _lockCheck;

  @override
  void initState() {
    super.initState();
    if (_validId) _lockCheck = Timer.periodic(lockCheckEvery, (_) => unawaited(_checkLock()));
  }

  @override
  void dispose() {
    _lockCheck?.cancel();
    super.dispose();
  }

  Future<void> _checkLock() async {
    if (!mounted || ModalRoute.of(context)?.isCurrent == false) return;
    bool locked;
    try {
      await ref.read(buyRepositoryProvider).listing(widget.listingId);
      locked = false;
    } on ApiFailure catch (failure) {
      if (failure.code != orderAlreadyLockedCode) return; // offline or other: keep what we know
      locked = true;
    }
    if (mounted && locked != _lockedByOther) setState(() => _lockedByOther = locked);
  }

  bool get _validId => ApiPaths.publicId.hasMatch(widget.listingId);

  void _back() => context.canPop() ? context.pop() : context.go(Routes.buy);

  void _report(PublicListing listing) => showReportSheet(context, listing: listing);

  void _confirm(PublicListing listing) => showBuyConfirmationSheet(context, listing: listing);

  @override
  Widget build(BuildContext context) {
    if (!_validId) return _frame(body: _unavailable(), listing: null);
    final state = ref.watch(listingDetailProvider(widget.listingId));
    final detail = state.phase == LoadPhase.ready ? state.value : null;
    final block = buyBlockFor(ref.watch(signedInAccountProvider));

    if (detail is PublicListing && widget.openConfirmation && !_confirmationShown && block == BuyBlock.none) {
      _confirmationShown = true;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _confirm(detail);
      });
    }

    final Widget body;
    final failure = state.failure;
    if (state.phase == LoadPhase.failed && failure != null) {
      body = switch (failure.kind) {
        _ when FailureText.isOffline(failure) => StOfflineState(
          onRetry: ref.read(listingDetailProvider(widget.listingId).notifier).refresh,
        ),
        _ when failure.code == orderAlreadyLockedCode => _locked(failure),
        _ when FailureText.of(failure) == FailureText.notAvailable => _unavailable(),
        _ => StErrorState(
          onRetry: ref.read(listingDetailProvider(widget.listingId).notifier).refresh,
          message: FailureText.of(failure),
        ),
      };
    } else if (detail == null) {
      body = const DelayedSkeleton(child: _DetailSkeleton());
    } else {
      body = _DetailContent(detail: detail, onReport: detail is PublicListing ? () => _report(detail) : null);
    }

    return _frame(
      body: body,
      listing: detail is PublicListing ? detail : null,
      action: detail == null
          ? null
          : _BuyBar(detail: detail, block: block, onBuy: _confirm, lockedByOther: _lockedByOther),
    );
  }

  Widget _frame({required Widget body, required PublicListing? listing, Widget? action}) {
    final width = MediaQuery.sizeOf(context).width;
    final side = math.max(Space.pageMargin(width), (width - 640) / 2);
    return ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: 'Product',
          leadingIcon: Symbols.arrow_back_rounded,
          leadingLabel: 'Back',
          onLeading: _back,
          trailing: listing == null ? null : _MoreOptionsButton(onReport: () => _report(listing)),
        ),
        body: RefreshIndicator(
          onRefresh: () async {
            if (!_validId) return;
            await Future.wait([
              ref.read(listingDetailProvider(widget.listingId).notifier).refresh(),
              if (listing != null) ref.read(reviewsProvider(listing.productId).notifier).refresh(),
            ]);
          },
          child: SingleChildScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [const OfflineBanner(), body]),
          ),
        ),
        bottomNavigationBar: action,
      ),
    );
  }

  Widget _locked(ApiFailure failure) => StStateBlock(
    motif: SpotMotif.error,
    title: failure.message ?? 'Order already locked.',
    message: 'Another buyer is paying for this item right now.',
    action: StButton.secondary(
      label: 'Back to Buy',
      onPressed: () {
        ref.invalidate(discoveryProvider);
        context.go(Routes.buy);
      },
    ),
  );

  Widget _unavailable() => StStateBlock(
    motif: SpotMotif.error,
    title: FailureText.notAvailable,
    message: 'It may have been sold or removed.',
    action: StButton.secondary(label: 'Back to Buy', onPressed: () => context.go(Routes.buy)),
  );
}

/// The overflow action: a labelled floating icon button (found on the device: the
/// platform popup button exposed no label to TalkBack) opening a one-item menu.
class _MoreOptionsButton extends StatelessWidget {
  const _MoreOptionsButton({required this.onReport});

  final VoidCallback onReport;

  Future<void> _open(BuildContext context) async {
    final button = context.findRenderObject()! as RenderBox;
    final overlay = Overlay.of(context).context.findRenderObject()! as RenderBox;
    final position = RelativeRect.fromRect(
      button.localToGlobal(Offset.zero, ancestor: overlay) & button.size,
      Offset.zero & overlay.size,
    );
    final choice = await showMenu<String>(
      context: context,
      position: position,
      items: const [PopupMenuItem(value: 'report', child: Text('Report this product'))],
    );
    if (choice == 'report') onReport();
  }

  @override
  Widget build(BuildContext context) => StFloatingIconButton(
    icon: Symbols.more_vert_rounded,
    semanticLabel: 'More options',
    onPressed: () => _open(context),
  );
}

class _DetailSkeleton extends StatelessWidget {
  const _DetailSkeleton();

  @override
  Widget build(BuildContext context) => const Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      AspectRatio(aspectRatio: 16 / 10, child: StSkeleton(height: 200)),
      SizedBox(height: Space.s4),
      StSkeleton(width: 240, height: 24),
      SizedBox(height: Space.s2),
      StSkeleton(width: 120),
      SizedBox(height: Space.s4),
      StSkeleton(width: 100, height: 28),
    ],
  );
}

class _DetailContent extends StatelessWidget {
  const _DetailContent({required this.detail, required this.onReport});

  final ListingDetail detail;
  final VoidCallback? onReport;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final public = detail is PublicListing ? detail as PublicListing : null;
    final own = detail is OwnListing ? detail as OwnListing : null;
    final licence = detail.licence;
    final typeCode = public?.productType ?? '';
    final type = productTypeDisplay(typeCode);
    final fileEntries = <(String, String)>[
      if (public?.contentType != null) ('File type', describeContentType(public!.contentType!)),
      if (public?.sizeBytes != null) ('Size', formatFileSize(public!.sizeBytes!)),
    ];

    Widget heading(String text) => Padding(
      padding: const EdgeInsets.only(top: Space.s6, bottom: Space.s2),
      child: Semantics(
        header: true,
        child: Text(text, style: AppType.titleM.copyWith(color: colors.textPrimary)),
      ),
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (public != null) _PreviewFrame(listing: public),
        const SizedBox(height: Space.s4),
        Semantics(
          header: true,
          child: Text(detail.title, style: AppType.headlineM.copyWith(color: colors.textPrimary)),
        ),
        const SizedBox(height: Space.s1),
        if (public != null)
          Text(
            '${type.label} · Version ${public.versionNo}',
            style: AppType.bodyM.copyWith(color: colors.textSecondary),
          ),
        if (own != null) ...[
          const SizedBox(height: Space.s2),
          Align(alignment: Alignment.centerLeft, child: listingStatusPill(own.status).pill()),
        ],
        const SizedBox(height: Space.s4),
        MoneyAmount(display: detail.price.display, size: AmountSize.l, label: 'Price'),
        heading('Licence'),
        StCard(
          child: StDefinitionList(
            entries: [
              ('Licence type', licence.typeName),
              ('Resale rights', licence.resaleAllowed ? 'Resale allowed' : 'No resale'),
              ('Transferability', licence.transferable ? 'Transferable' : 'Not transferable'),
            ],
          ),
        ),
        if (public != null) ...[
          heading('Purchase Reward'),
          StCard(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                CreditAmount(display: public.purchaseReward.label, label: 'Purchase Reward'),
                const SizedBox(height: Space.s3),
                // The mandatory disclaimer, in full and never collapsed (UI_SPEC §1).
                Text(public.rewardDisclaimer, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
              ],
            ),
          ),
        ],
        if (detail.description.isNotEmpty) ...[
          heading('Description'),
          Text(detail.description, style: AppType.bodyL.copyWith(color: colors.textPrimary)),
        ],
        if (fileEntries.isNotEmpty) ...[heading('File information'), StDefinitionList(entries: fileEntries)],
        heading('Reviews'),
        _ReviewsPreview(productId: detail.productId),
        if (onReport != null) ...[
          const SizedBox(height: Space.s6),
          const Divider(),
          const SizedBox(height: Space.s2),
          Align(
            alignment: Alignment.centerLeft,
            child: StButton.text(label: 'Report this product', icon: Symbols.flag_rounded, onPressed: onReport),
          ),
        ],
      ],
    );
  }
}

/// The preview, labelled "Preview": 1:1 for photos, 16:10 otherwise; the product-type
/// tile when the server supplies none.
class _PreviewFrame extends StatelessWidget {
  const _PreviewFrame({required this.listing});

  final PublicListing listing;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final square = ProductTypeDisplay.squarePreview(listing.productType);
    final width = MediaQuery.sizeOf(context).width;
    return Center(
      child: ConstrainedBox(
        constraints: BoxConstraints(maxWidth: square ? math.min(width, 480) : 640),
        child: Semantics(
          image: true,
          label: listing.previewUrl == null ? 'No preview' : 'Preview',
          excludeSemantics: true,
          child: ClipRRect(
            borderRadius: Radii.card,
            child: AspectRatio(
              aspectRatio: square ? 1 : 16 / 10,
              child: Stack(
                fit: StackFit.expand,
                children: [
                  ListingPreview(url: listing.previewUrl, productType: listing.productType, iconSize: 56),
                  Positioned(
                    left: Space.s3,
                    top: Space.s3,
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: Space.s2, vertical: 2),
                      decoration: BoxDecoration(color: colors.surface, borderRadius: Radii.pill),
                      child: Text('Preview', style: AppType.labelS.copyWith(color: colors.textSecondary)),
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

/// The reviews summary and the first reviews (masked names, server dates).
class _ReviewsPreview extends ConsumerWidget {
  const _ReviewsPreview({required this.productId});

  final String productId;

  static const int shown = 3;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final state = ref.watch(reviewsProvider(productId));
    final colors = AppColors.of(context);
    final failure = state.failure;
    if (state.phase == LoadPhase.failed && failure != null) {
      return Row(
        children: [
          Expanded(
            child: Text("Couldn't load reviews", style: AppType.bodyM.copyWith(color: colors.textSecondary)),
          ),
          StButton.text(label: 'Retry', onPressed: ref.read(reviewsProvider(productId).notifier).refresh),
        ],
      );
    }
    if (state.phase == LoadPhase.loading) return const DelayedSkeleton(child: SkeletonRows(count: 2));
    final summary = state.meta;
    if (state.items.isEmpty || summary == null || summary.count == 0) {
      return Text('No reviews yet', style: AppType.bodyM.copyWith(color: colors.textSecondary));
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ReviewSummaryLine(summary: summary),
        for (final review in state.items.take(shown))
          StReviewItem(
            rating: review.rating,
            reviewer: review.reviewer,
            date: formatDate(review.createdAt),
            text: review.text,
          ),
        if (summary.count > shown || state.hasMore)
          Align(
            alignment: Alignment.centerLeft,
            child: StButton.text(label: 'See all reviews', onPressed: () => context.push(Routes.reviews(productId))),
          ),
      ],
    );
  }
}

/// "4.5 out of 5 · 12 reviews" from the server's summary.
class ReviewSummaryLine extends StatelessWidget {
  const ReviewSummaryLine({required this.summary, super.key});

  final ReviewSummary summary;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final average = summary.averageRating;
    final text = average == null ? summary.countLabel : '$average out of 5 · ${summary.countLabel}';
    return Semantics(
      label: average == null ? summary.countLabel : 'Average rating $average out of 5, ${summary.countLabel}',
      excludeSemantics: true,
      child: Row(
        children: [
          Icon(Symbols.star_rounded, fill: 1, size: Sizes.iconSm, color: colors.textPrimary),
          const SizedBox(width: Space.s1),
          Flexible(
            child: Text(text, style: AppType.titleS.copyWith(color: colors.textPrimary)),
          ),
        ],
      ),
    );
  }
}

/// The sticky action bar: the price on the left and "Buy now" on the right, disabled
/// with the reason beneath when the server's answer does not allow buying.
class _BuyBar extends ConsumerWidget {
  const _BuyBar({required this.detail, required this.block, required this.onBuy, this.lockedByOther = false});

  final ListingDetail detail;
  final BuyBlock block;
  final ValueChanged<PublicListing> onBuy;

  /// Another buyer locked it while this page was open (D-155).
  final bool lockedByOther;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    final public = detail is PublicListing ? detail as PublicListing : null;
    final reason = public == null
        ? BuyBlockText.ownListing
        : (lockedByOther ? 'Another member is buying this item right now.' : BuyBlockText.of(block));
    final canBuy = public != null && block == BuyBlock.none && !lockedByOther;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: colors.background,
        border: Border(top: BorderSide(color: colors.hairline)),
      ),
      child: StStickyActionBar(
        children: [
          Row(
            children: [
              Expanded(
                child: MoneyAmount(display: detail.price.display, label: 'Price'),
              ),
              const SizedBox(width: Space.s3),
              StButton(
                label: 'Buy now',
                semanticLabel: 'Buy now, ${detail.title}',
                onPressed: canBuy ? () => onBuy(public) : null,
              ),
            ],
          ),
          if (reason != null)
            _ReasonRow(reason: reason, showReviewTerms: block == BuyBlock.termsRequired && public != null),
        ],
      ),
    );
  }
}

/// Why "Buy now" is disabled, with "Review terms" when the terms are missing. Under
/// large text the action moves below the reason (found on the device at 200 %).
class _ReasonRow extends ConsumerWidget {
  const _ReasonRow({required this.reason, required this.showReviewTerms});

  final String reason;
  final bool showReviewTerms;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    final text = Row(
      children: [
        Icon(Symbols.lock_rounded, size: Sizes.iconXs, color: colors.textSecondary),
        const SizedBox(width: Space.s1),
        Expanded(
          child: Text(reason, style: AppType.bodyS.copyWith(color: colors.textSecondary)),
        ),
      ],
    );
    if (!showReviewTerms) return text;
    final action = StButton.text(label: 'Review terms', onPressed: () => context.go(Routes.terms));
    if (stacksAtTextScale(context)) {
      return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [text, action]);
    }
    return Row(
      children: [
        Expanded(child: text),
        action,
      ],
    );
  }
}
