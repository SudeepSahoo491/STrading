/// Add a payment destination (screen spec §6.5): Bank (beneficiary name, the account
/// number entered twice, IFSC), UPI (UPI ID) or a UPI QR code (an image, PNG or JPEG up
/// to 4 MiB, with its UPI ID optional), then step-up (§48) and `POST
/// /v1/payment-destinations`. There is no approval step (D-062 item 2).
///
/// The checks here only help the seller type; the server validates and normalizes every
/// field. The seller may name the destination ("PhonePe QR", D-155). What the seller types stays in memory
/// while the form is open: it is never stored on the device or logged, the keyboard is
/// asked not to learn it, and the screen is protected from screenshots.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../../../app/routes.dart';
import '../../../core/network/api_failure.dart';
import '../../../core/providers.dart';
import '../../../core/security/platform_security.dart';
import '../../../design/design.dart';
import '../../auth/presentation/auth_widgets.dart';
import '../../auth/presentation/step_up_sheet.dart';
import '../application/sell_providers.dart';
import '../application/upload_flow.dart';
import '../data/sell_repository.dart';
import 'sell_widgets.dart';

/// Typing aids that mirror the server's formats (`payments/vault.py`); the server stays
/// the authority.
abstract final class DestinationFormat {
  static final RegExp name = RegExp(r"^[A-Za-z][A-Za-z .'-]{0,99}$");
  static final RegExp account = RegExp(r'^[0-9]{9,18}$');
  static final RegExp ifsc = RegExp(r'^[A-Z]{4}0[A-Z0-9]{6}$');
  static final RegExp upi = RegExp(r'^[a-z0-9][a-z0-9._-]{1,255}@[a-z][a-z0-9.-]{1,63}$');

  static String collapse(String value) => value.trim().split(RegExp(r'\s+')).join(' ');

  static String digits(String value) => value.replaceAll(RegExp(r'[\s-]'), '');
}

abstract final class DestinationText {
  static const String name = 'Enter the name exactly as the bank shows it.';
  static const String account = 'Enter a valid account number (9 to 18 digits).';
  static const String mismatch = "The account numbers don't match.";
  static const String ifsc = 'Enter a valid 11-character IFSC.';
  static const String upi = 'Enter a valid UPI ID.';
  static const String qr = 'Add the QR code image.';
  static const String qrHint = 'PNG or JPEG · up to 4 MiB';
  static const String qrUploaded = "Uploaded. It's checked when you save.";
  static const String label = 'Name (optional)';
  static const String labelHint = 'For example "PhonePe QR" or "SBI account", so you can pick the right one.';
  static const String labelInvalid = 'Use up to 40 letters, numbers or spaces.';
}

enum _Route { bank, upi, qr }

class AddDestinationPage extends ConsumerStatefulWidget {
  const AddDestinationPage({super.key});

  @override
  ConsumerState<AddDestinationPage> createState() => _AddDestinationPageState();
}

class _AddDestinationPageState extends ConsumerState<AddDestinationPage> {
  static const int _qrMaxBytes = 4 * 1024 * 1024;

  _Route _route = _Route.bank;
  final TextEditingController _name = TextEditingController();
  final TextEditingController _account = TextEditingController();
  final TextEditingController _confirm = TextEditingController();
  final TextEditingController _ifsc = TextEditingController();
  final TextEditingController _upi = TextEditingController();
  final TextEditingController _label = TextEditingController();
  final ActionKey _key = ActionKey();
  final Map<String, String> _errors = {};
  late final UploadFlow _qr;
  late final PlatformSecurity _security;
  String? _qrUploadId;
  bool _busy = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _security = ref.read(platformSecurityProvider);
    final repo = ref.read(sellRepositoryProvider);
    _qr = UploadFlow(
      picker: ref.read(documentPickerProvider),
      uploader: ref.read(fileUploaderProvider),
      mimeTypes: const ['image/png', 'image/jpeg'],
      maxBytes: _qrMaxBytes,
      issueTicket: (file, action) => repo.qrUploadTicket(
        fileName: file.name,
        contentType: file.contentType,
        sizeBytes: file.sizeBytes,
        action: action,
      ),
    );
  }

  @override
  void dispose() {
    for (final controller in [_name, _account, _confirm, _ifsc, _upi, _label]) {
      controller
        ..clear()
        ..dispose();
    }
    _qr.dispose();
    super.dispose();
  }

  Future<void> _pickQr() async {
    final id = await _qr.pickAndUpload();
    if (id != null) {
      _qrUploadId = id;
      _qr.note(EvidenceState.ready, DestinationText.qrUploaded);
    }
    if (mounted) setState(() => _errors.remove('qr'));
  }

  Future<void> _retryQr() async {
    final id = await _qr.retry();
    if (id != null) {
      _qrUploadId = id;
      _qr.note(EvidenceState.ready, DestinationText.qrUploaded);
    }
  }

  /// The draft for the chosen route, or null with field errors set.
  DestinationDraft? _draft() {
    _errors.clear();
    final named = DestinationFormat.collapse(_label.text);
    final label = named.isEmpty ? null : named;
    if (label != null && (label.length > 40 || RegExp(r'[\x00-\x1f\x7f]').hasMatch(label))) {
      _errors['label'] = DestinationText.labelInvalid;
    }
    switch (_route) {
      case _Route.bank:
        final name = DestinationFormat.collapse(_name.text);
        final account = DestinationFormat.digits(_account.text);
        final ifsc = _ifsc.text.trim().toUpperCase();
        if (!DestinationFormat.name.hasMatch(name)) _errors['beneficiary_name'] = DestinationText.name;
        if (!DestinationFormat.account.hasMatch(account)) {
          _errors['account_number'] = DestinationText.account;
        } else if (DestinationFormat.digits(_confirm.text) != account) {
          _errors['confirm'] = DestinationText.mismatch;
        }
        if (!DestinationFormat.ifsc.hasMatch(ifsc)) _errors['ifsc'] = DestinationText.ifsc;
        return _errors.isEmpty
            ? BankDestinationDraft(beneficiaryName: name, accountNumber: account, ifsc: ifsc, label: label)
            : null;
      case _Route.upi:
        final upi = _upi.text.trim().toLowerCase();
        if (!DestinationFormat.upi.hasMatch(upi)) _errors['upi_vpa'] = DestinationText.upi;
        return _errors.isEmpty ? UpiDestinationDraft(upiId: upi, label: label) : null;
      case _Route.qr:
        final upi = _upi.text.trim().toLowerCase();
        if (upi.isNotEmpty && !DestinationFormat.upi.hasMatch(upi)) _errors['upi_vpa'] = DestinationText.upi;
        final upload = _qrUploadId;
        if (upload == null) _errors['qr'] = DestinationText.qr;
        return _errors.isEmpty
            ? QrDestinationDraft(qrUploadId: upload!, upiId: upi.isEmpty ? null : upi, label: label)
            : null;
    }
  }

  Future<void> _save() async {
    final draft = _draft();
    setState(() => _error = null);
    if (draft == null) return;
    setState(() => _busy = true);
    try {
      await runWithStepUp(
        context,
        () => ref.read(sellRepositoryProvider).createDestination(draft, action: _key.next()),
      );
      _key.settle();
      if (!mounted) return;
      await ref.read(destinationsProvider.notifier).refresh();
      if (mounted) context.canPop() ? context.pop(true) : context.go(Routes.sellDestinations);
    } on StepUpCancelled {
      if (mounted) setState(() => _busy = false);
    } on ApiFailure catch (failure) {
      _key.settle(failure);
      if (!mounted) return;
      setState(() {
        _busy = false;
        final fields = [
          for (final detail in failure.details)
            if (detail.loc.startsWith('body.')) detail.loc.substring(5),
        ];
        if (failure.kind == ApiFailureKind.validation && fields.isNotEmpty) {
          for (final field in fields) {
            _errors[field] = switch (field) {
              'beneficiary_name' => DestinationText.name,
              'account_number' => DestinationText.account,
              'ifsc' => DestinationText.ifsc,
              'upi_vpa' => DestinationText.upi,
              'label' => DestinationText.labelInvalid,
              _ => SellText.checkDetails,
            };
          }
          if (fields.contains('qr_upload_id')) _error = DestinationText.qr;
        } else {
          _error = SellText.of(failure);
        }
      });
    }
  }

  void _leave() => context.canPop() ? context.pop(false) : context.go(Routes.sellDestinations);

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final side = sellSideMargin(context);
    return SecureScreen(
      security: _security,
      child: ClayScope(
        child: Scaffold(
          appBar: StSubPageTopBar(
            title: 'Add destination',
            leadingIcon: Symbols.close_rounded,
            leadingLabel: 'Close',
            onLeading: _leave,
          ),
          body: ListView(
            padding: EdgeInsets.fromLTRB(side, Space.s2, side, Space.s8),
            children: [
              StSegmentedTabs(
                labels: const ['Bank', 'UPI', 'QR code'],
                selectedIndex: _route.index,
                onChanged: _busy
                    ? (_) {}
                    : (index) => setState(() {
                        _route = _Route.values[index];
                        _errors.clear();
                        _error = null;
                      }),
              ),
              const SizedBox(height: Space.s5),
              StTextField(
                label: DestinationText.label,
                controller: _label,
                enabled: !_busy,
                textCapitalization: TextCapitalization.words,
                inputFormatters: [LengthLimitingTextInputFormatter(40)],
                helper: DestinationText.labelHint,
                errorText: _errors['label'],
              ),
              const SizedBox(height: Space.s4),
              ..._fields(),
              if (_error != null) ...[const SizedBox(height: Space.s3), InlineError(_error!)],
              const SizedBox(height: Space.s4),
              Para(
                "Your details are encrypted. Confirm it's you before saving.",
                style: AppType.caption.copyWith(color: colors.textTertiary),
              ),
            ],
          ),
          bottomNavigationBar: AboveKeyboard(
            child: StStickyActionBar(
              children: [StButton(label: 'Save', expand: true, loading: _busy, onPressed: _busy ? null : _save)],
            ),
          ),
        ),
      ),
    );
  }

  List<Widget> _fields() {
    Widget gap() => const SizedBox(height: Space.s4);
    switch (_route) {
      case _Route.bank:
        return [
          StTextField(
            label: 'Beneficiary name',
            controller: _name,
            enabled: !_busy,
            sensitive: true,
            textCapitalization: TextCapitalization.words,
            inputFormatters: [LengthLimitingTextInputFormatter(100)],
            errorText: _errors['beneficiary_name'],
          ),
          gap(),
          StTextField(
            label: 'Account number',
            controller: _account,
            enabled: !_busy,
            sensitive: true,
            monospace: true,
            keyboardType: TextInputType.number,
            inputFormatters: [FilteringTextInputFormatter.digitsOnly, LengthLimitingTextInputFormatter(18)],
            errorText: _errors['account_number'],
          ),
          gap(),
          StTextField(
            label: 'Confirm account number',
            controller: _confirm,
            enabled: !_busy,
            sensitive: true,
            monospace: true,
            keyboardType: TextInputType.number,
            inputFormatters: [FilteringTextInputFormatter.digitsOnly, LengthLimitingTextInputFormatter(18)],
            errorText: _errors['confirm'],
          ),
          gap(),
          StTextField(
            label: 'IFSC',
            controller: _ifsc,
            enabled: !_busy,
            sensitive: true,
            monospace: true,
            textCapitalization: TextCapitalization.characters,
            inputFormatters: [
              FilteringTextInputFormatter.allow(RegExp('[A-Za-z0-9]')),
              LengthLimitingTextInputFormatter(11),
            ],
            helper: '11 characters, for example the code on your cheque book.',
            errorText: _errors['ifsc'],
          ),
        ];
      case _Route.upi:
        return [
          StTextField(
            label: 'UPI ID',
            controller: _upi,
            enabled: !_busy,
            sensitive: true,
            keyboardType: TextInputType.emailAddress,
            inputFormatters: [LengthLimitingTextInputFormatter(320)],
            errorText: _errors['upi_vpa'],
          ),
        ];
      case _Route.qr:
        return [
          UploadCardView(
            flow: _qr,
            title: 'Choose the QR code image',
            hint: DestinationText.qrHint,
            onPick: () => unawaited(_pickQr()),
            onRetry: () => unawaited(_retryQr()),
          ),
          if (_errors['qr'] != null) ...[const SizedBox(height: Space.s2), InlineError(_errors['qr']!)],
          gap(),
          StTextField(
            label: 'UPI ID (optional)',
            controller: _upi,
            enabled: !_busy,
            sensitive: true,
            keyboardType: TextInputType.emailAddress,
            inputFormatters: [LengthLimitingTextInputFormatter(320)],
            errorText: _errors['upi_vpa'],
          ),
        ];
    }
  }
}
