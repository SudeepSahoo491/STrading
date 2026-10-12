/// Building blocks shared by the SELL screens: the idempotency key of one user action,
/// the blocked-selling banner, the wizard frame, the upload card, the price field with
/// the server's limit, and failure wording (state spec §1, §2, §6, §12).
library;

import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../core/network/api_failure.dart';
import '../../../core/network/idempotency.dart';
import '../../../design/design.dart';
import '../../auth/application/session_controller.dart';
import '../../auth/presentation/auth_widgets.dart';
import '../../shared/status_display.dart';
import '../application/sell_providers.dart';
import '../application/upload_flow.dart';
import '../data/sell_models.dart';
import '../data/sell_repository.dart';

/// One idempotency key per user action, re-sent on every retry of that action (state
/// spec §1 RETRY). A new action gets a new key once the previous one got a final
/// answer; a failed request never consumes its key on the server, so the step-up retry
/// and a network retry reuse it.
class ActionKey {
  String? _key;

  IdempotentAction next() => IdempotentAction(key: _key ??= newIdempotencyKey());

  /// Called after every answer: success or a failure a retry cannot fix ends the action.
  void settle([Object? failure]) {
    if (failure is ApiFailure && (failure.retryable || failure.kind == ApiFailureKind.stepUpRequired)) return;
    _key = null;
  }
}

/// User-facing SELL texts (UI_SPEC §7; state spec §12).
abstract final class SellText {
  static const String checkDetails = 'Check the details and try again.';
  static const String changed = 'This changed while you were here.';
  static const String integrity = "This device can't be verified.";

  /// The documented server answers keep their safe message; anything else is generic.
  static String of(ApiFailure failure) => switch (failure.kind) {
    ApiFailureKind.termsNotAccepted => SellBlockText.termsRequired,
    ApiFailureKind.accountRestricted => SellBlockText.restricted,
    ApiFailureKind.validation => checkDetails,
    ApiFailureKind.idempotencyKeyReused => changed,
    ApiFailureKind.integrityFailed => integrity,
    _ => FailureText.of(failure),
  };

  /// "Price exceeds your maximum of ₹X" / "The minimum price is ₹101" (UI_SPEC §7) from
  /// the server's `max_allowed` / `min_allowed`, or null for any other failure.
  static String? price(ApiFailure failure) {
    String? display(String key) {
      final money = failure.extra[key];
      return money is Map<String, Object?> && money['display'] is String ? money['display'] as String : null;
    }

    return switch (failure.code) {
      'PRICE_LIMIT_EXCEEDED' => 'Price exceeds your maximum of ${display('max_allowed') ?? 'the limit'}',
      'PRICE_BELOW_MINIMUM' => 'The minimum price is ${display('min_allowed') ?? '₹101'}',
      _ => null,
    };
  }
}

/// A paragraph that is its own accessibility node, so TalkBack reads it in place instead of
/// merging it into a neighbouring field or card (found on the device, D-096).
class Para extends StatelessWidget {
  const Para(this.data, {this.style, this.textAlign, super.key});

  final String data;
  final TextStyle? style;
  final TextAlign? textAlign;

  @override
  Widget build(BuildContext context) => Semantics(
    container: true,
    child: Text(data, style: style, textAlign: textAlign),
  );
}

/// Selling is blocked (state spec §2 CAPABILITY OFF, §3): the reason, and "Review terms"
/// when terms are missing.
class SellBlockBanner extends ConsumerWidget {
  const SellBlockBanner({required this.block, super.key});

  final SellBlock block;

  @override
  Widget build(BuildContext context, WidgetRef ref) {
    final restricted = block == SellBlock.restricted;
    return Padding(
      padding: const EdgeInsets.only(bottom: Space.s3),
      child: StBanner(
        family: restricted ? StatusFamily.restricted : StatusFamily.info,
        icon: restricted ? Symbols.lock_rounded : Symbols.info_rounded,
        message: SellBlockText.of(block)!,
        action: block == SellBlock.termsRequired
            ? StButton.text(label: 'Review terms', onPressed: ref.read(sessionControllerProvider.notifier).reviewTerms)
            : null,
      ),
    );
  }
}

/// The page body width used by every SELL screen: a centred column on wide screens.
double sellSideMargin(BuildContext context) {
  final width = MediaQuery.sizeOf(context).width;
  return math.max(Space.pageMargin(width), (width - 640) / 2);
}

/// The full-screen listing wizard frame (screen spec §6.2): "Step n of 11", the step
/// title, the content, and the bottom bar with "Back" and the primary action.
class WizardFrame extends StatelessWidget {
  const WizardFrame({
    required this.step,
    required this.stepLabel,
    required this.title,
    required this.child,
    required this.onClose,
    this.intro,
    this.onBack,
    this.primary,
    this.total = 11,
    super.key,
  });

  final int step;
  final int total;
  final String stepLabel;
  final String title;
  final String? intro;
  final Widget child;
  final VoidCallback onClose;
  final VoidCallback? onBack;

  /// The primary action of the step (L2).
  final Widget? primary;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final side = sellSideMargin(context);
    final back = onBack == null ? null : StButton.secondary(label: 'Back', expand: true, onPressed: onBack);
    final stack = stacksAtTextScale(context);
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) (onBack ?? onClose)();
      },
      child: ClayScope(
        child: Scaffold(
          appBar: StSubPageTopBar(
            title: 'New listing',
            leadingIcon: Symbols.close_rounded,
            leadingLabel: 'Close',
            onLeading: onClose,
          ),
          body: ListView(
            // Each step starts at its top (stepper and title), not at the previous
            // step's scroll position.
            key: ValueKey('$step $title'),
            padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
            children: [
              StWizardStepper(step: step, total: total, label: stepLabel),
              const SizedBox(height: Space.s5),
              Semantics(
                container: true,
                header: true,
                child: Text(title, style: AppType.headlineM.copyWith(color: colors.textPrimary)),
              ),
              if (intro != null) ...[
                const SizedBox(height: Space.s2),
                Para(intro!, style: AppType.bodyM.copyWith(color: colors.textSecondary)),
              ],
              const SizedBox(height: Space.s5),
              child,
            ],
          ),
          // Lifted above the keyboard, so "Continue" and "Back" stay reachable while typing
          // (found on the device: the bar sat behind the keyboard, D-096).
          bottomNavigationBar: (primary == null && back == null)
              ? null
              : AboveKeyboard(
                  child: StStickyActionBar(
                    children: [
                      if (stack || back == null || primary == null) ...[
                        ?primary,
                        ?back,
                      ] else
                        Row(
                          children: [
                            Expanded(child: back),
                            const SizedBox(width: Space.s3),
                            Expanded(child: primary!),
                          ],
                        ),
                    ],
                  ),
                ),
        ),
      ),
    );
  }
}

/// Keeps a bottom action bar above the on-screen keyboard.
class AboveKeyboard extends StatelessWidget {
  const AboveKeyboard({required this.child, super.key});

  final Widget child;

  @override
  Widget build(BuildContext context) => Padding(
    padding: EdgeInsets.only(bottom: MediaQuery.viewInsetsOf(context).bottom),
    child: child,
  );
}

/// A file upload card bound to an [UploadFlow] (state spec §6), with the actions each
/// state allows and progress announced at 25 % steps (state spec §13).
class UploadCardView extends StatelessWidget {
  const UploadCardView({
    required this.flow,
    required this.title,
    required this.hint,
    required this.onPick,
    required this.onRetry,
    this.canReplace = true,
    super.key,
  });

  final UploadFlow flow;
  final String title;
  final String hint;
  final VoidCallback onPick;
  final VoidCallback onRetry;
  final bool canReplace;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: flow,
    builder: (context, _) {
      final announcement = flow.takeAnnouncement();
      if (announcement != null) {
        unawaited(SemanticsService.announce(announcement, TextDirection.ltr));
      }
      final state = flow.state;
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          StEvidenceCard(
            state: state,
            title: title,
            hint: hint,
            fileName: flow.fileName,
            sizeLabel: flow.sizeLabel,
            progress: flow.progress,
            statusText: flow.statusText,
            onPick: onPick,
          ),
          if (state != EvidenceState.empty) const SizedBox(height: Space.s2),
          Wrap(
            alignment: WrapAlignment.end,
            spacing: Space.s2,
            children: [
              if (state == EvidenceState.uploading) StButton.text(label: 'Cancel upload', onPressed: flow.cancel),
              if (state == EvidenceState.failed || state == EvidenceState.selected)
                StButton.text(label: 'Try again', onPressed: onRetry),
              if (state == EvidenceState.failed ||
                  state == EvidenceState.rejected ||
                  state == EvidenceState.selected ||
                  (canReplace && state == EvidenceState.ready))
                StButton.text(
                  label: state == EvidenceState.ready ? 'Replace file' : 'Choose another file',
                  onPressed: onPick,
                ),
            ],
          ),
        ],
      );
    },
  );
}

/// The price field with the server's limit (UI_SPEC §7 step 7; screen spec §6.2 step 7):
/// a "₹" field with the numeric keypad, and under it the flat capacity helper
/// "Maximum price you can set: ₹X" from `POST /v1/listings/resale-preview`, asked
/// again (debounced) as the seller types. "Explain the rule" shows the server's own
/// explanation. The app never computes the maximum.
class PriceSection extends ConsumerStatefulWidget {
  const PriceSection({
    required this.subject,
    required this.controller,
    required this.onChanged,
    this.errorText,
    this.enabled = true,
    super.key,
  });

  final ListingSubject subject;
  final TextEditingController controller;

  /// The typed price in paise, or null when the field is empty.
  final ValueChanged<int?> onChanged;

  /// A failure from the save (for example `PRICE_LIMIT_EXCEEDED`).
  final String? errorText;
  final bool enabled;

  /// Whole rupees typed by the seller, in paise (the contract's integer unit).
  static int? paiseOf(String text) {
    final rupees = int.tryParse(text);
    return rupees == null ? null : rupees * 100;
  }

  @override
  ConsumerState<PriceSection> createState() => _PriceSectionState();
}

class _PriceSectionState extends ConsumerState<PriceSection> {
  static const Duration _debounce = Duration(milliseconds: 500);

  Timer? _timer;
  ListingLimit? _limit;
  ApiFailure? _failure;
  bool _loading = true;
  int _generation = 0;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _load() async {
    final generation = ++_generation;
    final price = PriceSection.paiseOf(widget.controller.text);
    setState(() => _loading = true);
    try {
      final limit = await ref.read(sellRepositoryProvider).listingLimit(widget.subject, pricePaise: price);
      if (!mounted || generation != _generation) return;
      setState(() {
        _limit = limit;
        _failure = null;
        _loading = false;
      });
    } on ApiFailure catch (failure) {
      if (!mounted || generation != _generation) return;
      setState(() {
        _failure = failure;
        _loading = false;
      });
    }
  }

  void _typed(String text) {
    widget.onChanged(PriceSection.paiseOf(text));
    _timer?.cancel();
    _timer = Timer(_debounce, _load);
  }

  String? get _limitError {
    final limit = _limit;
    final price = PriceSection.paiseOf(widget.controller.text);
    if (limit == null || price == null || limit.withinLimit != false) return null;
    return price > limit.maxAllowed.amountPaise
        ? 'Price exceeds your maximum of ${limit.maxAllowed.display}'
        : 'The minimum price is ${limit.minAllowed.display}';
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final limit = _limit;
    final failure = _failure;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        StTextField(
          label: 'Price',
          controller: widget.controller,
          prefixText: '₹',
          keyboardType: TextInputType.number,
          inputFormatters: [FilteringTextInputFormatter.digitsOnly, LengthLimitingTextInputFormatter(7)],
          enabled: widget.enabled,
          errorText: widget.errorText ?? _limitError,
          onChanged: _typed,
        ),
        const SizedBox(height: Space.s3),
        if (limit != null)
          CapacityIndicator(display: limit.maxAllowed.display, wording: CapacityWording.maximumPrice)
        else if (_loading)
          const StSkeleton(width: 220, height: 20)
        else if (failure != null) ...[
          InlineError(SellText.of(failure)),
          Align(
            alignment: Alignment.centerLeft,
            child: StButton.text(label: 'Retry', onPressed: _load),
          ),
        ],
        if (limit != null)
          Align(
            alignment: Alignment.centerLeft,
            child: StButton.text(
              label: 'Explain the rule',
              onPressed: () => showStBottomSheet<void>(
                context,
                title: 'How the maximum is set',
                builder: (sheetContext) => Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Para(limit.explanation, style: AppType.bodyM.copyWith(color: colors.textPrimary)),
                    const SizedBox(height: Space.s4),
                    StButton.secondary(label: 'Close', onPressed: () => Navigator.of(sheetContext).pop()),
                  ],
                ),
              ),
            ),
          ),
      ],
    );
  }
}

/// The route icon of a destination type.
IconData destinationIcon(String type) => switch (type) {
  'BANK' => Symbols.account_balance_rounded,
  'UPI' => Symbols.currency_rupee_rounded,
  'QR' => Symbols.qr_code_2_rounded,
  _ => Symbols.payments_rounded,
};

/// The destination's status pill (state spec §8): Active, Unavailable, and the QR
/// image check while it runs.
PillSpec destinationPill(PaymentDestination destination) {
  if (destination.isUnavailable) {
    return const PillSpec('Unavailable', StatusFamily.neutral, Symbols.pause_circle_rounded);
  }
  if (destination.type == 'QR' && destination.qrStatus == 'PROCESSING') {
    return const PillSpec('Checking file', StatusFamily.info, Symbols.progress_activity_rounded);
  }
  if (destination.type == 'QR' && destination.qrStatus == 'REJECTED') {
    return const PillSpec('Image not accepted', StatusFamily.error, Symbols.cancel_rounded);
  }
  return destination.status == 'ACTIVE'
      ? const PillSpec('Active', StatusFamily.verified, Symbols.check_circle_rounded)
      : PillSpec(destination.status, StatusFamily.neutral, Symbols.info_rounded);
}
