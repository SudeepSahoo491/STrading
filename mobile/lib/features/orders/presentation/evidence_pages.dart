/// Payment evidence (UI_SPEC §6, §7; screen spec §5.2, §5.5, §6.7).
///
/// The buyer types the UTR and the amount they actually paid, and adds a screenshot. That amount
/// is never pre-filled: it is the buyer's own statement. The seller types the UTR only; their
/// amount is read from their screenshot on the server (D-111). The file goes
/// through the signed upload; the server scans, hashes, reads it (OCR) and analyses it, and
/// nothing here can pass or fail that. Success is the server's "verification pending", never a
/// green "paid".
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/network/idempotency.dart';
import '../../../core/providers.dart';
import '../../../core/security/platform_security.dart';
import '../../../design/design.dart';
import '../../sell/application/upload_flow.dart';
import '../../shared/active_order.dart';
import '../../shared/status_display.dart';
import '../application/order_providers.dart';
import '../data/order_models.dart';
import 'order_page.dart';

abstract final class EvidenceLimits {
  static const int _mib = 1024 * 1024;

  /// Payment screenshots (D-064 item 7). A convenience only: the server re-checks.
  static const List<String> imageTypes = ['image/jpeg', 'image/png', 'image/webp'];
  static const int imageBytes = 8 * _mib;
  static const String imageHint = 'JPEG or PNG';
  static final RegExp utr = RegExp(r'^[A-Za-z0-9]{6,40}$');
}

class OrderEvidencePage extends ConsumerStatefulWidget {
  const OrderEvidencePage({required this.orderId, super.key});

  final String orderId;

  @override
  ConsumerState<OrderEvidencePage> createState() => _OrderEvidencePageState();
}

class _OrderEvidencePageState extends ConsumerState<OrderEvidencePage> {
  final _utr = TextEditingController();
  final _amount = TextEditingController();
  late final UploadFlow _upload;
  String? _utrError;
  String? _amountError;
  String? _fileError;
  String? _error;
  String? _submitKey;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    final repository = ref.read(orderRepositoryProvider);
    _upload = UploadFlow(
      picker: ref.read(documentPickerProvider),
      uploader: ref.read(fileUploaderProvider),
      mimeTypes: EvidenceLimits.imageTypes,
      maxBytes: EvidenceLimits.imageBytes,
      issueTicket: (file, action) => repository.evidenceUpload(
        widget.orderId,
        fileName: file.name,
        contentType: file.contentType,
        sizeBytes: file.sizeBytes,
        action: action,
      ),
    )..addListener(_changed);
  }

  void _changed() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _utr.dispose();
    _amount.dispose();
    _upload
      ..removeListener(_changed)
      ..dispose();
    super.dispose();
  }

  Future<void> _submit(OrderDetail order) async {
    final utr = _utr.text.trim();
    final amount = order.isBuyer ? parseRupees(_amount.text) : null;
    final uploadId = _upload.uploadedId;
    setState(() {
      _utrError = EvidenceLimits.utr.hasMatch(utr) ? null : 'Enter the reference from your payment app';
      _amountError = order.isBuyer && amount == null ? 'Enter the amount, for example 1000' : null;
      _fileError = uploadId == null ? 'Add the payment screenshot' : null;
      _error = null;
    });
    if (_utrError != null || _amountError != null || _fileError != null) return;
    setState(() => _busy = true);
    _submitKey ??= newIdempotencyKey();
    try {
      await ref
          .read(orderRepositoryProvider)
          .submitEvidence(
            widget.orderId,
            buyer: order.isBuyer,
            utr: utr,
            amountPaise: amount,
            paymentRoute: order.paymentRoute,
            uploadId: uploadId!,
            action: IdempotentAction(key: _submitKey),
          );
      ref
        ..invalidate(orderProvider(widget.orderId))
        ..invalidate(activeOrderProvider);
      if (mounted) context.canPop() ? context.pop() : context.go(Routes.order(widget.orderId));
    } on ApiFailure catch (failure) {
      if (!failure.retryable) _submitKey = null;
      if (mounted) {
        setState(() {
          _busy = false;
          _error = FailureText.of(failure);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final state = ref.watch(orderProvider(widget.orderId));
    final order = state.value;
    final side = Space.pageMargin(MediaQuery.sizeOf(context).width);
    final buyer = order?.isBuyer ?? true;
    return SecureScreen(
      security: ref.watch(platformSecurityProvider),
      child: ClayScope(
        child: Scaffold(
          appBar: StSubPageTopBar(
            title: 'Evidence',
            leadingIcon: Symbols.arrow_back_rounded,
            leadingLabel: 'Back',
            onLeading: () => context.canPop() ? context.pop() : context.go(Routes.order(widget.orderId)),
          ),
          body: order == null
              ? (state.hasError
                    ? StErrorState(
                        onRetry: () => ref.invalidate(orderProvider(widget.orderId)),
                        message: FailureText.generic,
                      )
                    : const Center(child: CircularProgressIndicator()))
              : ListView(
                  padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
                  children: [
                    Text(
                      buyer ? 'Add your payment evidence' : 'Add your evidence',
                      style: AppType.headlineM.copyWith(color: colors.textPrimary),
                    ),
                    const SizedBox(height: Space.s2),
                    Text(
                      buyer
                          ? 'Enter what you actually paid.'
                          : 'Add your reference and screenshot. The amount is read from your screenshot.',
                      style: AppType.bodyM.copyWith(color: colors.textSecondary),
                    ),
                    const SizedBox(height: Space.s4),
                    StTextField(
                      label: 'UTR / transaction reference',
                      helper: 'The reference from your payment app',
                      controller: _utr,
                      monospace: true,
                      errorText: _utrError,
                      textInputAction: TextInputAction.next,
                      enabled: !_busy,
                    ),
                    if (buyer) ...[
                      const SizedBox(height: Space.s3),
                      StTextField(
                        label: 'Amount paid',
                        prefixText: '₹',
                        controller: _amount,
                        keyboardType: const TextInputType.numberWithOptions(decimal: true),
                        errorText: _amountError,
                        enabled: !_busy,
                      ),
                    ],
                    const SizedBox(height: Space.s3),
                    StEvidenceCard(
                      state: _upload.state,
                      title: buyer ? 'Payment screenshot' : 'Payment received screenshot or confirmation',
                      hint: EvidenceLimits.imageHint,
                      fileName: _upload.fileName,
                      sizeLabel: _upload.sizeLabel,
                      progress: _upload.progress,
                      statusText: _upload.statusText,
                      onPick: _busy ? null : () => unawaited(_upload.pickAndUpload()),
                      onReplace: _busy ? null : () => unawaited(_upload.pickAndUpload()),
                    ),
                    if (_fileError != null) ...[
                      const SizedBox(height: Space.s2),
                      Text(
                        _fileError!,
                        style: AppType.bodyS.copyWith(color: colors.status(StatusFamily.error).onContainer),
                      ),
                    ],
                    if (buyer) ...[
                      const SizedBox(height: Space.s3),
                      const StBanner(
                        family: StatusFamily.info,
                        icon: Symbols.schedule_rounded,
                        message: OrderText.afterEvidenceNote,
                      ),
                    ],
                    const SizedBox(height: Space.s3),
                    const StBanner(
                      family: StatusFamily.info,
                      icon: Symbols.shield_rounded,
                      message:
                          'Never upload your UPI PIN, password or OTP. Hide unrelated personal or financial details.',
                    ),
                    if (_error != null) ...[
                      const SizedBox(height: Space.s3),
                      StBanner(family: StatusFamily.error, icon: Symbols.error_rounded, message: _error!),
                    ],
                  ],
                ),
          bottomNavigationBar: order == null
              ? null
              : StStickyActionBar(
                  children: [
                    StButton(
                      label: 'Submit evidence',
                      expand: true,
                      loading: _busy,
                      onPressed: _busy || _upload.busy ? null : () => _submit(order),
                    ),
                  ],
                ),
        ),
      ),
    );
  }
}

/// Evidence staff asked for, or of the remaining payment after an underpayment (screen spec §5.4,
/// §5.5). One file at a time through the same signed upload; the server re-checks everything.
class AdditionalEvidencePage extends ConsumerStatefulWidget {
  const AdditionalEvidencePage({required this.orderId, required this.caseId, super.key});

  final String orderId;
  final String caseId;

  @override
  ConsumerState<AdditionalEvidencePage> createState() => _AdditionalEvidencePageState();
}

class _AdditionalEvidencePageState extends ConsumerState<AdditionalEvidencePage> {
  final _utr = TextEditingController();
  final _note = TextEditingController();
  late final UploadFlow _upload;
  String? _error;
  String? _key;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    final repository = ref.read(orderRepositoryProvider);
    _upload = UploadFlow(
      picker: ref.read(documentPickerProvider),
      uploader: ref.read(fileUploaderProvider),
      mimeTypes: const [...EvidenceLimits.imageTypes, 'application/pdf', 'video/mp4'],
      maxBytes: 50 * 1024 * 1024,
      issueTicket: (file, action) => repository.reviewUpload(
        widget.caseId,
        fileName: file.name,
        contentType: file.contentType,
        sizeBytes: file.sizeBytes,
        action: action,
      ),
    )..addListener(_changed);
  }

  void _changed() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _utr.dispose();
    _note.dispose();
    _upload
      ..removeListener(_changed)
      ..dispose();
    super.dispose();
  }

  Future<void> _send() async {
    final uploadId = _upload.uploadedId;
    if (uploadId == null) {
      setState(() => _error = 'Add a file first');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    _key ??= newIdempotencyKey();
    final utr = _utr.text.trim();
    final note = _note.text.trim();
    try {
      await ref
          .read(orderRepositoryProvider)
          .submitAdditionalEvidence(
            widget.caseId,
            uploadIds: [uploadId],
            utr: utr.isEmpty ? null : utr,
            note: note.isEmpty ? null : note,
            action: IdempotentAction(key: _key),
          );
      ref
        ..invalidate(orderProvider(widget.orderId))
        ..invalidate(activeOrderProvider);
      if (mounted) context.canPop() ? context.pop() : context.go(Routes.order(widget.orderId));
    } on ApiFailure catch (failure) {
      if (!failure.retryable) _key = null;
      if (mounted) {
        setState(() {
          _busy = false;
          _error = FailureText.of(failure);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final side = Space.pageMargin(MediaQuery.sizeOf(context).width);
    return SecureScreen(
      security: ref.watch(platformSecurityProvider),
      child: ClayScope(
        child: Scaffold(
          appBar: StSubPageTopBar(
            title: 'Additional evidence',
            leadingIcon: Symbols.arrow_back_rounded,
            leadingLabel: 'Back',
            onLeading: () => context.canPop() ? context.pop() : context.go(Routes.order(widget.orderId)),
          ),
          body: ListView(
            padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
            children: [
              StEvidenceCard(
                state: _upload.state,
                title: 'Evidence file',
                hint: 'Image up to 8 MB, PDF up to 15 MB, MP4 up to 50 MB',
                fileName: _upload.fileName,
                sizeLabel: _upload.sizeLabel,
                progress: _upload.progress,
                statusText: _upload.statusText,
                onPick: _busy ? null : () => unawaited(_upload.pickAndUpload()),
                onReplace: _busy ? null : () => unawaited(_upload.pickAndUpload()),
              ),
              const SizedBox(height: Space.s3),
              StTextField(
                label: 'UTR / transaction reference (optional)',
                controller: _utr,
                monospace: true,
                enabled: !_busy,
              ),
              const SizedBox(height: Space.s3),
              StTextField(label: 'Note (optional)', controller: _note, minLines: 2, maxLines: 4, enabled: !_busy),
              if (_error != null) ...[
                const SizedBox(height: Space.s3),
                StBanner(family: StatusFamily.error, icon: Symbols.error_rounded, message: _error!),
              ],
            ],
          ),
          bottomNavigationBar: StStickyActionBar(
            children: [
              StButton(
                label: 'Send evidence',
                expand: true,
                loading: _busy,
                onPressed: _busy || _upload.busy ? null : _send,
              ),
            ],
          ),
        ),
      ),
    );
  }
}
