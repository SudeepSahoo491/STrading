/// My listings and the listing detail (screen spec §6.3, §6.4).
///
/// * My listings: `GET /v1/listings/my` with title, price (money), status pill and the
///   listing type; pull to refresh, paging, empty, error and offline states.
/// * Listing detail: `GET /v1/listings/{id}` (the seller's own view): the status pill,
///   the server's dates, details, and the actions the server accepts in that state:
///   "Edit details" (display title and description; the price only while a draft;
///   content never changes, D-049 item 6), "Payment destinations", "Publish" and
///   "Cancel listing". The server re-checks every action; a conflict refreshes the
///   screen. Settlement, payment verification, `next_action` and order deadlines are
///   not listing data and are never shown here (the Orders gate).
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/format/display_format.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/connectivity.dart';
import '../../../design/design.dart';
import '../../auth/presentation/auth_widgets.dart';
import '../../auth/presentation/step_up_sheet.dart';
import '../../shared/loading.dart';
import '../../shared/screen_parts.dart';
import '../../shared/status_display.dart';
import '../application/sell_providers.dart';
import '../data/sell_models.dart';
import '../data/sell_repository.dart';
import 'sell_widgets.dart';

/// The back action of a SELL sub-page.
void popOrSell(BuildContext context) => context.canPop() ? context.pop() : context.go(Routes.sell);

class MyListingsPage extends ConsumerWidget {
  const MyListingsPage({super.key});

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final offline = ref.watch(connectivityProvider) == ConnectivityStatus.offline;
    final state = ref.watch(sellerListingsProvider);
    final notifier = ref.read(sellerListingsProvider.notifier);
    final failure = state.failure;
    final side = sellSideMargin(context);
    return ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: 'My listings',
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
                      motif: SpotMotif.tag,
                      title: 'No listings yet',
                      message: 'Listings appear here once you create them.',
                      action: StButton.secondary(
                        label: 'Start a new listing',
                        onPressed: () => context.push(Routes.sellNew),
                      ),
                    )
                  else ...[
                    for (final item in state.items) _ListingRow(item: item),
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

class _ListingRow extends StatelessWidget {
  const _ListingRow({required this.item});

  final SellerListingSummary item;

  @override
  Widget build(BuildContext context) {
    final pill = listingStatusPill(item.status);
    final type = listingTypeLabel(item.listingType);
    return StListRow(
      title: item.title,
      subtitle: '$type · ${formatDate(item.createdAt)}',
      detail: Padding(
        padding: const EdgeInsets.only(top: Space.s1),
        child: Wrap(
          spacing: Space.s2,
          runSpacing: Space.s1,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            MoneyAmount(display: item.price.display, size: AmountSize.s),
            pill.pill(),
          ],
        ),
      ),
      trailing: const Icon(Symbols.chevron_right_rounded),
      semanticLabel: '${item.title}, $type, price ${item.price.display}, ${pill.label}',
      onTap: () => context.push(Routes.sellListing(item.listingId)),
    );
  }
}

class SellerListingPage extends ConsumerStatefulWidget {
  const SellerListingPage({required this.listingId, super.key});

  final String listingId;

  @override
  ConsumerState<SellerListingPage> createState() => _SellerListingPageState();
}

class _SellerListingPageState extends ConsumerState<SellerListingPage> {
  final ActionKey _publishKey = ActionKey();
  final ActionKey _cancelKey = ActionKey();
  bool _busy = false;
  String? _error;

  SellRepository get _repo => ref.read(sellRepositoryProvider);

  Future<void> _refresh() => ref.read(sellerListingProvider(widget.listingId).notifier).refresh();

  /// After a successful change: the old error no longer applies (found on the device:
  /// a publish error stayed after a later successful edit, D-096).
  Future<void> _afterChange() async {
    if (mounted) setState(() => _error = null);
    listingsChangedFrom(ref);
    await _refresh();
  }

  Future<void> _handle(ApiFailure failure) async {
    if (!mounted) return;
    setState(() {
      _busy = false;
      _error = SellText.price(failure) ?? SellText.of(failure);
    });
    if (failure.kind == ApiFailureKind.conflict || failure.kind == ApiFailureKind.idempotencyKeyReused) {
      await _afterChange();
      if (mounted) showStSnackbar(context, SellText.changed);
    }
  }

  Future<void> _publish(SellerListing listing) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await runWithStepUp(context, () => _repo.publish(listing.listingId, action: _publishKey.next()));
      _publishKey.settle();
      if (mounted) setState(() => _busy = false);
      await _afterChange();
    } on StepUpCancelled {
      if (mounted) setState(() => _busy = false);
    } on ApiFailure catch (failure) {
      _publishKey.settle(failure);
      await _handle(failure);
    }
  }

  Future<void> _cancel(SellerListing listing) async {
    final confirmed = await showStConfirmDialog(
      context,
      title: 'Cancel this listing?',
      message: listing.listingType == 'ORIGINAL'
          ? 'Buyers will no longer see it, and its product is deleted from STrading. To sell it '
                'again, upload it again. This cannot be undone.'
          : 'Buyers will no longer see it. This cannot be undone.',
      confirmLabel: 'Cancel listing',
    );
    if (!confirmed || !mounted) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await _repo.cancel(listing.listingId, action: _cancelKey.next());
      _cancelKey.settle();
      if (mounted) setState(() => _busy = false);
      await _afterChange();
      if (mounted) showStSnackbar(context, 'Listing cancelled');
    } on ApiFailure catch (failure) {
      _cancelKey.settle(failure);
      await _handle(failure);
    }
  }

  Future<void> _edit(SellerListing listing) async {
    final saved = await showStBottomSheet<bool>(
      context,
      title: 'Edit details',
      builder: (_) => EditListingContent(listing: listing),
    );
    if (saved ?? false) {
      await _afterChange();
      if (mounted) showStSnackbar(context, 'Listing updated');
    }
  }

  Future<void> _destinations(SellerListing listing) async {
    final saved = await showStBottomSheet<bool>(
      context,
      title: 'Payment destinations',
      builder: (_) => ListingDestinationsContent(listingId: listing.listingId),
    );
    if ((saved ?? false) && mounted) {
      setState(() => _error = null);
      showStSnackbar(context, 'Payment destinations saved');
    }
  }

  @override
  Widget build(BuildContext context) {
    final state = ref.watch(sellerListingProvider(widget.listingId));
    final listing = state.value;
    final failure = state.failure;
    final side = sellSideMargin(context);
    return ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: 'Listing',
          leadingIcon: Symbols.arrow_back_rounded,
          leadingLabel: 'Back',
          onLeading: () => popOrSell(context),
        ),
        body: RefreshIndicator(
          onRefresh: _refresh,
          child: ListView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
            children: [
              const OfflineBanner(),
              if (listing == null && state.phase == LoadPhase.failed && failure != null)
                FailureText.isOffline(failure)
                    ? StOfflineState(onRetry: _refresh)
                    : StErrorState(onRetry: _refresh, message: FailureText.of(failure))
              else if (listing == null)
                const DelayedSkeleton(child: SkeletonRows(count: 3))
              else
                _ListingDetail(
                  listing: listing,
                  busy: _busy,
                  error: _error,
                  onEdit: () => _edit(listing),
                  onDestinations: () => _destinations(listing),
                  onPublish: () => _publish(listing),
                  onCancel: () => _cancel(listing),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

class _ListingDetail extends StatelessWidget {
  const _ListingDetail({
    required this.listing,
    required this.busy,
    required this.error,
    required this.onEdit,
    required this.onDestinations,
    required this.onPublish,
    required this.onCancel,
  });

  final SellerListing listing;
  final bool busy;
  final String? error;
  final VoidCallback onEdit;
  final VoidCallback onDestinations;
  final VoidCallback onPublish;
  final VoidCallback onCancel;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final pill = listingStatusPill(listing.status);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Align(alignment: Alignment.centerLeft, child: pill.pill()),
        const SizedBox(height: Space.s3),
        Semantics(
          container: true,
          header: true,
          child: Text(listing.title, style: AppType.headlineM.copyWith(color: colors.textPrimary)),
        ),
        const SizedBox(height: Space.s2),
        MoneyAmount(display: listing.price.display, size: AmountSize.l, label: 'Price'),
        if (listing.status == 'PENDING_CONTROLS') ...[
          const SizedBox(height: Space.s3),
          const StBanner(
            family: StatusFamily.warning,
            icon: Symbols.pending_actions_rounded,
            message: "Awaiting checks. Buyers can't see this listing until the checks pass.",
          ),
        ],
        if (listing.description.isNotEmpty) ...[
          const SizedBox(height: Space.s4),
          Para(listing.description, style: AppType.bodyM.copyWith(color: colors.textPrimary)),
        ],
        const SizedBox(height: Space.s4),
        StCard(
          child: StDefinitionList(
            entries: [
              ('Listing type', listingTypeLabel(listing.listingType)),
              ('Licence type', listing.licence.typeName),
              ('Visible to buyers', listing.availableToBuyers ? 'Yes' : 'No'),
              ('Created', formatDateTime(listing.createdAt)),
              if (listing.publishedAt != null) ('Published', formatDateTime(listing.publishedAt!)),
              if (listing.soldAt != null) ('Sold', formatDateTime(listing.soldAt!)),
              if (listing.cancelledAt != null) ('Cancelled', formatDateTime(listing.cancelledAt!)),
            ],
          ),
        ),
        if (error != null) ...[const SizedBox(height: Space.s3), InlineError(error!)],
        const SizedBox(height: Space.s5),
        if (listing.isDraft) ...[
          StButton(label: 'Publish', expand: true, loading: busy, onPressed: busy ? null : onPublish),
          const SizedBox(height: Space.s2),
        ],
        if (listing.canEdit) ...[
          StButton.secondary(
            label: 'Edit details',
            icon: Symbols.edit_rounded,
            expand: true,
            onPressed: busy ? null : onEdit,
          ),
          const SizedBox(height: Space.s2),
        ],
        if (listing.canSetDestinations) ...[
          StButton.secondary(
            label: 'Payment destinations',
            icon: Symbols.account_balance_rounded,
            expand: true,
            onPressed: busy ? null : onDestinations,
          ),
          const SizedBox(height: Space.s2),
        ],
        if (listing.canCancel) StButton.text(label: 'Cancel listing', onPressed: busy ? null : onCancel),
        if (listing.isLockedForBuyer)
          Para(
            "A buyer is paying for this listing. It can't be cancelled now.",
            style: AppType.caption.copyWith(color: AppColors.of(context).textTertiary),
          ),
      ],
    );
  }
}

/// "Edit details" (screen spec §6.4): the display title and description in any state
/// the server accepts, and the price only while the listing is a draft (with the
/// server's limit). The file or content never changes through an edit.
class EditListingContent extends ConsumerStatefulWidget {
  const EditListingContent({required this.listing, super.key});

  final SellerListing listing;

  @override
  ConsumerState<EditListingContent> createState() => _EditListingContentState();
}

class _EditListingContentState extends ConsumerState<EditListingContent> {
  late final TextEditingController _title = TextEditingController(text: widget.listing.displayTitle ?? '');
  late final TextEditingController _description = TextEditingController(text: widget.listing.displayDescription ?? '');
  late final TextEditingController _price = TextEditingController(text: '${widget.listing.price.amountPaise ~/ 100}');
  final ActionKey _key = ActionKey();
  int? _pricePaise;
  bool _busy = false;
  String? _error;
  String? _priceError;

  @override
  void dispose() {
    _title.dispose();
    _description.dispose();
    _price.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final listing = widget.listing;
    final title = _title.text.trim();
    final description = _description.text.trim();
    final price = listing.isDraft ? _pricePaise : null;
    setState(() {
      _busy = true;
      _error = null;
      _priceError = null;
    });
    try {
      await runWithStepUp(
        context,
        () => ref
            .read(sellRepositoryProvider)
            .updateListing(
              listing.listingId,
              displayTitle: title.isEmpty || title == listing.displayTitle ? null : title,
              displayDescription: description == (listing.displayDescription ?? '') ? null : description,
              pricePaise: price == null || price == listing.price.amountPaise ? null : price,
              action: _key.next(),
            ),
      );
      _key.settle();
      if (mounted) Navigator.of(context).pop(true);
    } on StepUpCancelled {
      if (mounted) setState(() => _busy = false);
    } on ApiFailure catch (failure) {
      _key.settle(failure);
      if (!mounted) return;
      final price = SellText.price(failure);
      setState(() {
        _busy = false;
        if (price != null) {
          _priceError = price;
        } else {
          _error = SellText.of(failure);
        }
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final listing = widget.listing;
    return ClayScope(
      child: Flexible(
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Para(
                "The file and its content can't change through an edit.",
                style: AppType.bodyM.copyWith(color: colors.textSecondary),
              ),
              const SizedBox(height: Space.s4),
              StTextField(
                label: 'Title shown to buyers',
                controller: _title,
                helper: 'Leave empty to keep "${listing.title}".',
                inputFormatters: [LengthLimitingTextInputFormatter(ProductLimits.title)],
                enabled: !_busy,
              ),
              const SizedBox(height: Space.s4),
              StTextField(
                label: 'Description shown to buyers',
                controller: _description,
                minLines: 3,
                maxLines: 8,
                keyboardType: TextInputType.multiline,
                inputFormatters: [LengthLimitingTextInputFormatter(ProductLimits.description)],
                enabled: !_busy,
              ),
              if (listing.isDraft) ...[
                const SizedBox(height: Space.s4),
                PriceSection(
                  subject: ListingSubject.of(listing),
                  controller: _price,
                  enabled: !_busy,
                  errorText: _priceError,
                  onChanged: (paise) => setState(() {
                    _pricePaise = paise;
                    _priceError = null;
                  }),
                ),
              ],
              if (_error != null) ...[const SizedBox(height: Space.s3), InlineError(_error!)],
              const SizedBox(height: Space.s5),
              StButton(label: 'Save', expand: true, loading: _busy, onPressed: _busy ? null : _save),
              const SizedBox(height: Space.s2),
              StButton.text(label: 'Cancel', onPressed: () => Navigator.of(context).pop(false)),
            ],
          ),
        ),
      ),
    );
  }
}

/// Chooses the saved destinations a listing offers. The listing response does not say
/// which destinations it offers today, so the choice replaces the current one.
class ListingDestinationsContent extends ConsumerStatefulWidget {
  const ListingDestinationsContent({required this.listingId, super.key});

  final String listingId;

  @override
  ConsumerState<ListingDestinationsContent> createState() => _ListingDestinationsContentState();
}

class _ListingDestinationsContentState extends ConsumerState<ListingDestinationsContent> {
  final List<String> _selected = [];
  final ActionKey _key = ActionKey();
  bool _busy = false;
  String? _error;

  Future<void> _save() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ref
          .read(sellRepositoryProvider)
          .setListingDestinations(widget.listingId, List.of(_selected), action: _key.next());
      _key.settle();
      if (mounted) Navigator.of(context).pop(true);
    } on ApiFailure catch (failure) {
      _key.settle(failure);
      if (mounted) {
        setState(() {
          _busy = false;
          _error = SellText.of(failure);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final state = ref.watch(destinationsProvider);
    final list = state.value;
    final failure = state.failure;
    return ClayScope(
      child: Flexible(
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Para(
                'Choose where buyers can pay you for this listing. This replaces the current choice. '
                'Buyers see only the destination chosen for their order.',
                style: AppType.bodyM.copyWith(color: colors.textSecondary),
              ),
              const SizedBox(height: Space.s4),
              if (list == null && failure != null)
                InlineError(SellText.of(failure))
              else if (list == null)
                const StSkeleton(height: 56)
              else if (list.items.isEmpty)
                Para(
                  'No payment destinations yet. Add one from Payment destinations in Sell.',
                  style: AppType.bodyM.copyWith(color: colors.textPrimary),
                )
              else
                for (final destination in list.items) ...[
                  StSelectCard(
                    multiple: true,
                    title: destination.title,
                    description: destination.maskedIdentifier.isEmpty ? null : destination.maskedIdentifier,
                    icon: destinationIcon(destination.type),
                    trailing: destinationPill(destination).pill(),
                    selected: _selected.contains(destination.destinationId),
                    onTap: _busy
                        ? null
                        : () => setState(
                            () => _selected.contains(destination.destinationId)
                                ? _selected.remove(destination.destinationId)
                                : _selected.add(destination.destinationId),
                          ),
                  ),
                  const SizedBox(height: Space.s2),
                ],
              if (_error != null) ...[const SizedBox(height: Space.s3), InlineError(_error!)],
              const SizedBox(height: Space.s4),
              StButton(
                label: 'Save',
                expand: true,
                loading: _busy,
                onPressed: _busy || _selected.isEmpty ? null : () => unawaited(_save()),
              ),
              const SizedBox(height: Space.s2),
              StButton.text(label: 'Cancel', onPressed: () => Navigator.of(context).pop(false)),
            ],
          ),
        ),
      ),
    );
  }
}
