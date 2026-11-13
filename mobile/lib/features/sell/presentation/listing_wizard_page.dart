/// The listing wizard, listing part (UI_SPEC §7 steps 7–9 and 11; screen spec §6.2):
/// licence and price → payment destination → preview → publish, for a product that
/// moderation approved, or for an owned item whose licence the server says may be resold.
/// A resale needs no moderation (D-049 item 6) and its buyer receives the seller's licence
/// type, so the licence is shown, not chosen.
///
/// * Price: the server's limit is asked as the seller types (`resale-preview`); the app
///   never computes it. "Continue" creates the DRAFT listing (`POST /v1/listings`), or
///   changes a draft's price (`PATCH`), so the preview shows the server's own price text.
/// * Payment destination: the saved destinations this listing offers
///   (`PUT /v1/listings/{id}/payment-destinations`); buyers see only the one chosen for
///   their order.
/// * Publish: `POST /v1/listings/{id}/publish`; the server answers PUBLISHED or
///   PENDING_CONTROLS ("Awaiting checks", invisible to buyers until checks pass).
/// * Step-up: at ₹5,000 or more the server asks for it (`STEP_UP_REQUIRED`) at create,
///   price change and publish; the action is retried with the same key afterwards.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/network/api_failure.dart';
import '../../../design/design.dart';
import '../../auth/presentation/auth_widgets.dart';
import '../../auth/presentation/step_up_sheet.dart';
import '../../buy/domain/product_type.dart';
import '../../buy/presentation/listing_preview.dart';
import '../../owned/application/owned_providers.dart';
import '../../shared/loading.dart';
import '../../shared/status_display.dart';
import '../application/sell_providers.dart';
import '../data/sell_models.dart';
import '../data/sell_repository.dart';
import 'product_wizard_page.dart' show DelayedSpinner;
import 'sell_widgets.dart';

enum _Step {
  price(8, 'Price', 'Licence and price'),
  destination(9, 'Payment destination', 'Where buyers pay you'),
  preview(10, 'Preview', 'How buyers will see it'),
  publish(11, 'Publish', 'Publish your listing'),
  done(11, 'Publish', 'Listing sent');

  const _Step(this.number, this.label, this.title);

  final int number;
  final String label;
  final String title;
}

abstract final class ListingText {
  static const String buyersSeeOne = 'Buyers see only the destination chosen for their order.';
  static const String licenceFixed = "The licence can't change after the listing is created.";
  static const String resaleLicence = 'Buyers receive the same licence type as yours.';
  static const String banned =
      "Sell only what is yours or what you have the right to sell. Copyrighted content you don't own, "
      'sexual content, and illegal or harmful products are banned. If a report is upheld, the listing '
      'is cancelled.';
  static const String rewardNote = 'Buyers also see the Purchase Reward that STrading calculates for this price.';
  static const String published = 'Published';
  static const String publishedText = 'Buyers can find it in BUY now.';
  static const String awaitingChecks = 'Awaiting checks';
  static const String awaitingChecksText = "Buyers can't see it until the checks pass.";
}

class ListingWizardPage extends ConsumerStatefulWidget {
  const ListingWizardPage({required String this.productId, super.key}) : licenceId = null;

  const ListingWizardPage.resale({required String this.licenceId, super.key}) : productId = null;

  final String? productId;
  final String? licenceId;

  @override
  ConsumerState<ListingWizardPage> createState() => _ListingWizardPageState();
}

class _ListingWizardPageState extends ConsumerState<ListingWizardPage> {
  _Step _step = _Step.price;
  String? _productType;
  String? _previewUrl;
  ApiFailure? _loadFailure;
  OfferedLicence? _licence;
  final TextEditingController _price = TextEditingController();
  int? _pricePaise;
  String? _priceError;
  SellerListing? _listing;
  final List<String> _selected = [];
  bool _busy = false;
  String? _error;

  final ActionKey _saveKey = ActionKey();
  final ActionKey _destinationKey = ActionKey();
  final ActionKey _publishKey = ActionKey();

  SellRepository get _repo => ref.read(sellRepositoryProvider);

  bool get _isResale => widget.licenceId != null;

  ListingSubject get _subject {
    final licence = widget.licenceId;
    return licence != null ? ListingSubject.resale(licence) : ListingSubject.original(widget.productId!);
  }

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  @override
  void dispose() {
    _price.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() => _loadFailure = null);
    try {
      final licenceId = widget.licenceId;
      if (licenceId != null) {
        final owned = ref.read(ownedRepositoryProvider);
        final item = await owned.item(licenceId);
        final licence = await owned.licence(licenceId);
        if (mounted) {
          setState(() {
            _productType = item.productType;
            _licence = OfferedLicence.of(licence.licenceTypeCode);
          });
        }
        return;
      }
      final product = await _repo.product(widget.productId!);
      if (mounted) {
        setState(() {
          _productType = product.productType;
          _previewUrl = product.currentVersion?.previewUrl;
        });
      }
    } on ApiFailure catch (failure) {
      if (mounted) setState(() => _loadFailure = failure);
    }
  }

  void _go(_Step step) => setState(() {
    _step = step;
    _error = null;
  });

  void _failed(ApiFailure failure) {
    final price = SellText.price(failure);
    setState(() {
      _busy = false;
      if (price != null && _step == _Step.price) {
        _priceError = price;
      } else {
        _error = price ?? SellText.of(failure);
      }
    });
  }

  // ---- step 8: licence and price -------------------------------------------------------
  Future<void> _savePrice() async {
    final price = _pricePaise;
    final licence = _licence;
    if (price == null || (licence == null && !_isResale)) return;
    final existing = _listing;
    setState(() {
      _busy = true;
      _error = null;
      _priceError = null;
    });
    try {
      final listing = await runWithStepUp(context, () {
        if (existing == null) {
          return _repo.createListing(
            subject: _subject,
            licence: _isResale ? null : licence,
            pricePaise: price,
            action: _saveKey.next(),
          );
        }
        if (existing.price.amountPaise == price) return Future.value(existing);
        return _repo.updateListing(existing.listingId, pricePaise: price, action: _saveKey.next());
      });
      _saveKey.settle();
      listingsChangedFrom(ref);
      if (!mounted) return;
      setState(() {
        _listing = listing;
        _busy = false;
      });
      _go(_Step.destination);
    } on StepUpCancelled {
      if (mounted) setState(() => _busy = false);
    } on ApiFailure catch (failure) {
      _saveKey.settle(failure);
      if (mounted) _failed(failure);
    }
  }

  // ---- step 9: payment destinations ---------------------------------------------------
  Future<void> _saveDestinations() async {
    final listing = _listing!;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await _repo.setListingDestinations(listing.listingId, List.of(_selected), action: _destinationKey.next());
      _destinationKey.settle();
      if (!mounted) return;
      setState(() => _busy = false);
      _go(_Step.preview);
    } on ApiFailure catch (failure) {
      _destinationKey.settle(failure);
      if (mounted) _failed(failure);
    }
  }

  Future<void> _addDestination() async {
    await context.push<bool>(Routes.sellAddDestination);
    if (mounted) await ref.read(destinationsProvider.notifier).refresh();
  }

  // ---- step 11: publish ----------------------------------------------------------------
  Future<void> _publish() async {
    final listing = _listing!;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final published = await runWithStepUp(
        context,
        () => _repo.publish(listing.listingId, action: _publishKey.next()),
      );
      _publishKey.settle();
      listingsChangedFrom(ref);
      if (!mounted) return;
      setState(() {
        _listing = published;
        _busy = false;
      });
      _go(_Step.done);
    } on StepUpCancelled {
      if (mounted) setState(() => _busy = false);
    } on ApiFailure catch (failure) {
      _publishKey.settle(failure);
      if (mounted) _failed(failure);
    }
  }

  // ---- navigation ----------------------------------------------------------------------
  void _leave() => context.canPop() ? context.pop() : context.go(Routes.sell);

  Future<void> _close() async {
    if (_listing == null || _step == _Step.done) {
      _leave();
      return;
    }
    final leave = await showStConfirmDialog(
      context,
      title: 'Leave this listing?',
      message: 'The draft listing is kept. Continue it later from My listings.',
      confirmLabel: 'Leave',
      cancelLabel: 'Stay',
      destructive: false,
    );
    if (leave && mounted) _leave();
  }

  VoidCallback? get _back => switch (_step) {
    _Step.destination => () => _go(_Step.price),
    _Step.preview => () => _go(_Step.destination),
    _Step.publish => () => _go(_Step.preview),
    _ => null,
  };

  // ---- build -------------------------------------------------------------------------
  @override
  Widget build(BuildContext context) {
    final productType = _productType;
    if (productType == null) {
      return ClayScope(
        child: Scaffold(
          appBar: StSubPageTopBar(
            title: 'New listing',
            leadingIcon: Symbols.close_rounded,
            leadingLabel: 'Close',
            onLeading: _leave,
          ),
          body: ListView(
            padding: EdgeInsets.symmetric(horizontal: sellSideMargin(context), vertical: Space.s4),
            children: [
              if (_loadFailure == null)
                const DelayedSpinner()
              else if (FailureText.isOffline(_loadFailure!))
                StOfflineState(onRetry: _load)
              else
                StErrorState(onRetry: _load, message: FailureText.of(_loadFailure!)),
            ],
          ),
        ),
      );
    }
    return WizardFrame(
      step: _step.number,
      stepLabel: _step.label,
      title: _step == _Step.done ? _doneTitle : _step.title,
      onClose: _close,
      onBack: _busy ? null : _back,
      primary: _primary,
      child: _content(context, productType),
    );
  }

  String get _doneTitle => _listing?.status == 'PUBLISHED' ? ListingText.published : ListingText.awaitingChecks;

  Widget? get _primary {
    Widget button(String label, Future<void> Function()? onPressed) =>
        StButton(label: label, expand: true, loading: _busy, onPressed: _busy || onPressed == null ? null : onPressed);
    return switch (_step) {
      _Step.price => button('Continue', (_licence == null && !_isResale) || _pricePaise == null ? null : _savePrice),
      _Step.destination => button('Continue', _selected.isEmpty ? null : _saveDestinations),
      _Step.preview => button('Continue', () async => _go(_Step.publish)),
      _Step.publish => button('Publish', _publish),
      _Step.done => StButton(
        label: 'View listing',
        expand: true,
        onPressed: () => context.go(Routes.sellListing(_listing!.listingId)),
      ),
    };
  }

  Widget _content(BuildContext context, String productType) {
    final colors = AppColors.of(context);
    final error = _error == null
        ? null
        : Padding(
            padding: const EdgeInsets.only(top: Space.s3),
            child: InlineError(_error!),
          );
    final listing = _listing;
    switch (_step) {
      case _Step.price:
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const StBanner(family: StatusFamily.warning, icon: Symbols.gavel_rounded, message: ListingText.banned),
            const SizedBox(height: Space.s4),
            Semantics(
              container: true,
              header: true,
              child: Text('Licence buyers receive', style: AppType.titleM.copyWith(color: colors.textPrimary)),
            ),
            const SizedBox(height: Space.s2),
            for (final licence in _isResale ? [?_licence] : OfferedLicence.values) ...[
              StSelectCard(
                title: licence.label,
                description: licence.summary,
                selected: _licence == licence,
                onTap: listing != null || _busy || _isResale ? null : () => setState(() => _licence = licence),
              ),
              const SizedBox(height: Space.s2),
            ],
            if (_isResale)
              Para(ListingText.resaleLicence, style: AppType.caption.copyWith(color: colors.textTertiary))
            else if (listing != null)
              Para(ListingText.licenceFixed, style: AppType.caption.copyWith(color: colors.textTertiary)),
            const SizedBox(height: Space.s5),
            PriceSection(
              subject: _subject,
              controller: _price,
              enabled: !_busy,
              errorText: _priceError,
              onChanged: (paise) => setState(() {
                _pricePaise = paise;
                _priceError = null;
              }),
            ),
            ?error,
          ],
        );
      case _Step.destination:
        return _DestinationChoice(
          selected: _selected,
          onToggle: (id) => setState(() => _selected.contains(id) ? _selected.remove(id) : _selected.add(id)),
          onAdd: _addDestination,
          error: error,
        );
      case _Step.preview:
        return ListingPreviewCard(listing: listing!, productType: productType, previewUrl: _previewUrl);
      case _Step.publish:
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            StCard(
              child: StDefinitionList(
                entries: [
                  ('Product', listing!.title),
                  ('Price', listing.price.display),
                  ('Licence', listing.licence.typeName),
                  ('Payment destinations', '${_selected.length} selected'),
                ],
              ),
            ),
            const SizedBox(height: Space.s3),
            Para(
              'Publishing makes it available to buyers once the checks pass.',
              style: AppType.bodyM.copyWith(color: colors.textSecondary),
            ),
            ?error,
          ],
        );
      case _Step.done:
        final published = listing!.status == 'PUBLISHED';
        return StStateBlock(
          motif: published ? SpotMotif.seal : SpotMotif.shelf,
          title: published ? ListingText.published : ListingText.awaitingChecks,
          message: published ? ListingText.publishedText : ListingText.awaitingChecksText,
          action: listingStatusPill(listing.status).pill(),
        );
    }
  }
}

/// Step 9: the saved destinations as selectable cards (several may be offered; the
/// buyer picks the route for an order), with "Add destination".
class _DestinationChoice extends ConsumerWidget {
  const _DestinationChoice({required this.selected, required this.onToggle, required this.onAdd, this.error});

  final List<String> selected;
  final ValueChanged<String> onToggle;
  final VoidCallback onAdd;
  final Widget? error;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final colors = AppColors.of(context);
    final state = ref.watch(destinationsProvider);
    final notifier = ref.read(destinationsProvider.notifier);
    final list = state.value;
    final failure = state.failure;
    final children = <Widget>[
      Para(ListingText.buyersSeeOne, style: AppType.bodyM.copyWith(color: colors.textSecondary)),
      const SizedBox(height: Space.s4),
    ];
    if (state.phase == LoadPhase.failed && failure != null && list == null) {
      children.add(
        FailureText.isOffline(failure)
            ? StOfflineState(onRetry: notifier.refresh)
            : StErrorState(onRetry: notifier.refresh, message: SellText.of(failure)),
      );
    } else if (list == null) {
      children.add(const DelayedSpinner());
    } else {
      if (list.items.isEmpty) {
        children.add(
          Para(
            'No payment destinations yet. Add one so buyers can pay you.',
            style: AppType.bodyM.copyWith(color: colors.textPrimary),
          ),
        );
      }
      for (final destination in list.items) {
        children
          ..add(
            StSelectCard(
              multiple: true,
              title: destination.title,
              description: destination.maskedIdentifier.isEmpty ? null : destination.maskedIdentifier,
              icon: destinationIcon(destination.type),
              trailing: destinationPill(destination).pill(),
              selected: selected.contains(destination.destinationId),
              onTap: () => onToggle(destination.destinationId),
            ),
          )
          ..add(const SizedBox(height: Space.s2));
      }
      children.add(
        Align(
          alignment: Alignment.centerLeft,
          child: StButton.text(
            label: 'Add destination',
            icon: Symbols.add_rounded,
            onPressed: list.atLimit ? null : onAdd,
          ),
        ),
      );
      if (list.atLimit) {
        children.add(
          Para(
            'You can save up to ${list.maxDestinations}',
            style: AppType.caption.copyWith(color: colors.textTertiary),
          ),
        );
      }
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [...children, ?error]);
  }
}

/// The listing as buyers will see it (screen spec §6.2 step 9), from the server's own
/// values, with a "Preview" ribbon. The Purchase Reward is calculated by the server
/// for buyers and is not part of the seller's listing response, so it is not shown.
class ListingPreviewCard extends StatelessWidget {
  const ListingPreviewCard({required this.listing, required this.productType, this.previewUrl, super.key});

  final SellerListing listing;
  final String productType;
  final String? previewUrl;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final type = productTypeDisplay(productType);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Align(
          alignment: Alignment.centerLeft,
          child: StStatusPill(family: StatusFamily.info, label: 'Preview', icon: Symbols.visibility_rounded),
        ),
        const SizedBox(height: Space.s3),
        StCard(
          padding: const EdgeInsets.all(Space.s3),
          child: Semantics(
            container: true,
            label:
                'Preview: ${listing.title}, ${type.label}, ${listing.licence.indicator}, price ${listing.price.display}',
            excludeSemantics: true,
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                ClipRRect(
                  borderRadius: BorderRadius.circular(Radii.sm),
                  child: SizedBox.square(
                    dimension: 88,
                    child: ListingPreview(url: previewUrl, productType: productType),
                  ),
                ),
                const SizedBox(width: Space.s3),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(listing.title, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                      const SizedBox(height: 2),
                      Text(type.label, style: AppType.caption.copyWith(color: colors.textTertiary)),
                      const SizedBox(height: Space.s2),
                      StLicencePill(label: listing.licence.indicator, icon: listing.licence.indicatorIcon),
                      const SizedBox(height: Space.s2),
                      MoneyAmount(display: listing.price.display),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
        if (listing.description.isNotEmpty) ...[
          const SizedBox(height: Space.s4),
          Para(listing.description, style: AppType.bodyM.copyWith(color: colors.textPrimary)),
        ],
        const SizedBox(height: Space.s4),
        StDefinitionList(
          entries: [
            ('Licence type', listing.licence.typeName),
            ('Resale rights', listing.licence.resaleAllowed ? 'Resale allowed' : 'No resale'),
            ('Transferability', listing.licence.transferable ? 'Transferable' : 'Not transferable'),
          ],
        ),
        const SizedBox(height: Space.s3),
        Para(ListingText.rewardNote, style: AppType.caption.copyWith(color: colors.textTertiary)),
      ],
    );
  }
}
