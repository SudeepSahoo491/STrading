/// The report sheet (UI_SPEC §5; screen spec §4.4): a category, a reason, "Send
/// report", then "Report received — we'll review it." only (owner, 2026-10-11: the
/// server's note is not shown after a report, D-095). The server decides everything: a
/// repeated report returns the same open report, a concurrent duplicate or one's own
/// product answers 409 with a safe message, and the hourly limit answers 429.
///
/// Optional attachments (up to five) use the Customer Care upload, which the server also
/// accepts for a report; the report is complete without them.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../core/network/api_failure.dart';
import '../../../core/providers.dart';
import '../../../design/design.dart';
import '../../auth/presentation/auth_widgets.dart';
import '../../shared/status_display.dart';
import '../../support/application/support_attachments.dart';
import '../../support/application/support_providers.dart';
import '../../support/presentation/customer_care_pages.dart' show AttachmentTrayView;
import '../application/buy_providers.dart';
import '../data/buy_models.dart';

Future<void> showReportSheet(BuildContext context, {required PublicListing listing}) => showStBottomSheet<void>(
  context,
  title: 'Report this product',
  builder: (_) => ReportContent(listing: listing),
);

abstract final class ReportText {
  static const String received = "Report received — we'll review it.";
  static const String terms = 'Accept the buyer terms to send reports.';
  static const String restricted = 'Reporting is paused while your account is restricted.';
  static const String gone = "This product isn't available anymore.";
  static const String invalid = 'Check the reason and try again.';
  static const int maxReason = 2000;
}

enum _Stage { editing, sending, received, alreadyOpen }

class ReportContent extends ConsumerStatefulWidget {
  const ReportContent({required this.listing, super.key});

  final PublicListing listing;

  @override
  ConsumerState<ReportContent> createState() => _ReportContentState();
}

class _ReportContentState extends ConsumerState<ReportContent> {
  final TextEditingController _reason = TextEditingController();
  ReportCategory? _category;
  _Stage _stage = _Stage.editing;
  String? _error;
  String? _serverMessage;
  late final AttachmentTray _tray;

  @override
  void initState() {
    super.initState();
    _tray = AttachmentTray(
      picker: ref.read(documentPickerProvider),
      uploader: ref.read(fileUploaderProvider),
      repository: ref.read(supportRepositoryProvider),
    )..addListener(_trayChanged);
  }

  void _trayChanged() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _tray
      ..removeListener(_trayChanged)
      ..dispose();
    _reason.dispose();
    super.dispose();
  }

  bool get _ready =>
      _category != null && _reason.text.trim().isNotEmpty && _stage == _Stage.editing && _tray.readyToSend;

  Future<void> _send() async {
    setState(() {
      _stage = _Stage.sending;
      _error = null;
    });
    try {
      await ref
          .read(buyRepositoryProvider)
          .report(
            productId: widget.listing.productId,
            listingId: widget.listing.listingId,
            category: _category!,
            reason: _reason.text.trim(),
            uploadIds: _tray.uploadIds,
          );
      if (!mounted) return;
      setState(() {
        _stage = _Stage.received;
      });
    } on ApiFailure catch (failure) {
      if (!mounted) return;
      setState(() {
        if (failure.kind == ApiFailureKind.conflict) {
          _stage = _Stage.alreadyOpen;
          _serverMessage = failure.message ?? FailureText.generic;
          return;
        }
        _stage = _Stage.editing;
        _error = switch (failure.kind) {
          ApiFailureKind.termsNotAccepted => ReportText.terms,
          ApiFailureKind.accountRestricted => ReportText.restricted,
          ApiFailureKind.notFound => ReportText.gone,
          ApiFailureKind.validation => ReportText.invalid,
          _ => FailureText.of(failure),
        };
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    if (_stage == _Stage.received || _stage == _Stage.alreadyOpen) {
      final received = _stage == _Stage.received;
      return ClayScope(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Semantics(
              liveRegion: true,
              child: Row(
                children: [
                  Icon(
                    received ? Symbols.check_circle_rounded : Symbols.info_rounded,
                    color: colors.status(received ? StatusFamily.verified : StatusFamily.info).foreground,
                  ),
                  const SizedBox(width: Space.s2),
                  Expanded(
                    child: Text(
                      received ? ReportText.received : _serverMessage!,
                      style: AppType.titleM.copyWith(color: colors.textPrimary),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: Space.s5),
            StButton(label: 'Done', expand: true, onPressed: () => Navigator.of(context).pop()),
          ],
        ),
      );
    }
    return ClayScope(
      child: Flexible(
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text('What is wrong with this product?', style: AppType.bodyM.copyWith(color: colors.textSecondary)),
              const SizedBox(height: Space.s2),
              for (final category in ReportCategory.values)
                StRadioRow(
                  label: category.label,
                  selected: _category == category,
                  onTap: _stage == _Stage.editing ? () => setState(() => _category = category) : null,
                ),
              const SizedBox(height: Space.s4),
              StTextField(
                label: 'Reason',
                controller: _reason,
                enabled: _stage == _Stage.editing,
                minLines: 3,
                maxLines: 6,
                keyboardType: TextInputType.multiline,
                inputFormatters: [LengthLimitingTextInputFormatter(ReportText.maxReason)],
                helper: 'Tell us what you noticed.',
                onChanged: (_) => setState(() {}),
              ),
              const SizedBox(height: Space.s4),
              AttachmentTrayView(tray: _tray, enabled: _stage == _Stage.editing),
              if (_error != null) ...[const SizedBox(height: Space.s3), InlineError(_error!)],
              const SizedBox(height: Space.s5),
              StButton(
                label: 'Send report',
                expand: true,
                loading: _stage == _Stage.sending,
                onPressed: _ready ? _send : null,
              ),
              const SizedBox(height: Space.s2),
              StButton.text(label: 'Cancel', onPressed: () => Navigator.of(context).pop()),
            ],
          ),
        ),
      ),
    );
  }
}
