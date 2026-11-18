/// The listing wizard, product part (UI_SPEC §7 steps 1–6 and 10; screen spec §6.2):
/// product type → name → description and tags → upload → rights declaration → licence
/// and rights evidence (licensed resale only) → submit for moderation.
///
/// The order follows the API: a product is created with its name, description and tags
/// (`POST /v1/products`; there is no product update endpoint), and a file can only be
/// uploaded to an existing product, so "Description and tags" comes before "Upload".
/// A listing can only be created for an approved product with accepted rights
/// (`RIGHTS_NOT_VERIFIED` otherwise), so the price, payment destination, preview and
/// publish steps (8–11) continue in the listing part once moderation approves it.
///
/// The server keeps the draft: a seller who leaves continues it from My products.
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
import '../../../design/design.dart';
import '../../auth/presentation/auth_widgets.dart';
import '../../buy/domain/product_type.dart';
import '../../shared/status_display.dart';
import '../application/sell_providers.dart';
import '../application/upload_flow.dart';
import '../data/sell_models.dart';
import '../data/sell_repository.dart';
import 'sell_widgets.dart';

/// The V1 upload allowlist (UI_SPEC §7 step 3, D-067). The picker filter and the hint
/// only help the seller; the server checks extension, type, content and codecs.
abstract final class ProductFileHint {
  static const List<String> mimeTypes = [
    'image/jpeg',
    'image/png',
    'image/webp',
    'image/svg+xml',
    'application/pdf',
    'video/mp4',
    'video/x-matroska',
    'audio/mpeg',
  ];

  /// The largest V1 product file (a video); the server applies each type's own limit.
  static const int maxBytes = 1024 * 1024 * 1024;

  static const String text =
      'JPG, PNG, WebP, SVG, PDF, MP4 or MKV (H.264 + AAC) and MP3. '
      'Software, 3D asset and Other products cannot upload files yet.';
}

/// Rights evidence files (images, PDF, video, MP3; the server's policy decides).
abstract final class EvidenceFileHint {
  static const List<String> mimeTypes = [
    'image/jpeg',
    'image/png',
    'image/webp',
    'application/pdf',
    'video/mp4',
    'video/x-matroska',
    'audio/mpeg',
  ];
  static const int maxBytes = 100 * 1024 * 1024;
  static const String text = 'A licence, receipt or other proof · JPG, PNG, WebP, PDF, MP4, MKV or MP3';
}

abstract final class WizardText {
  static const String submitted = "Submitted — you'll be notified when approved";
  static const String submittedNext =
      'Moderation checks the product and its rights. Once it is approved, open it from My products '
      'to set the price and publish it.';
  static const List<String> notSufficient = [
    'YouTube',
    'Google Images',
    'Telegram',
    'Personal-use licences',
    'Pirated content',
  ];
}

enum _Step {
  type(1, 'Product type', 'What are you selling?'),
  name(2, 'Product name', 'Name your product'),
  details(3, 'Description and tags', 'Describe it'),
  upload(4, 'Upload', 'Upload the file'),
  rights(5, 'Rights declaration', 'Your rights to sell it'),
  evidence(6, 'Licence and rights evidence', 'Your licence to resell it'),
  submit(7, 'Submit', 'Submit your product'),
  submitted(7, 'Submit', 'Submitted');

  const _Step(this.number, this.label, this.title);

  final int number;
  final String label;
  final String title;
}

class ProductWizardPage extends ConsumerStatefulWidget {
  const ProductWizardPage({this.productId, super.key});

  /// An existing draft to continue (from My products); null starts a new product.
  final String? productId;

  @override
  ConsumerState<ProductWizardPage> createState() => _ProductWizardPageState();
}

class _ProductWizardPageState extends ConsumerState<ProductWizardPage> {
  static const Duration _pollEvery = Duration(seconds: 3);
  // Up to 5 minutes (owner request #12): a sleeping file checker needs time to start.
  static const int _maxPolls = 100;

  _Step _step = _Step.type;
  String? _type;
  final TextEditingController _title = TextEditingController();
  final TextEditingController _description = TextEditingController();
  final TextEditingController _tagInput = TextEditingController();
  final List<String> _tags = [];

  SellerProduct? _product;
  ProductRights? _rights;
  DeclarationPolicy? _policy;
  ApiFailure? _loadFailure;
  bool _loading = false;
  bool _busy = false;
  String? _error;

  final ActionKey _createKey = ActionKey();
  final ActionKey _versionKey = ActionKey();
  final ActionKey _declareKey = ActionKey();
  final ActionKey _evidenceKey = ActionKey();
  final ActionKey _submitKey = ActionKey();

  UploadFlow? _fileFlow;
  UploadFlow? _evidenceFlow;
  Timer? _poll;
  int _polls = 0;
  bool _pollStopped = false;

  RightsOrigin? _origin;
  final TextEditingController _holder = TextEditingController();
  final TextEditingController _licenceId = TextEditingController();
  final TextEditingController _licenceName = TextEditingController();
  bool? _resaleAllowed;
  bool? _transferAllowed;
  DateTime? _expiry;
  EvidenceType _evidenceType = EvidenceType.licenceDocument;
  String? _pendingEvidenceUpload;
  bool _submittedHere = false;

  SellRepository get _repo => ref.read(sellRepositoryProvider);

  @override
  void initState() {
    super.initState();
    final id = widget.productId;
    if (id != null) unawaited(_resume(id));
  }

  @override
  void dispose() {
    _poll?.cancel();
    _fileFlow?.dispose();
    _evidenceFlow?.dispose();
    for (final controller in [_title, _description, _tagInput, _holder, _licenceId, _licenceName]) {
      controller.dispose();
    }
    super.dispose();
  }

  // ---- loading and resuming ----------------------------------------------------------
  Future<void> _resume(String productId) async {
    setState(() {
      _loading = true;
      _loadFailure = null;
    });
    try {
      final product = await _repo.product(productId);
      final rights = await _repo.rights(productId);
      if (!mounted) return;
      _product = product;
      _rights = rights;
      _origin = rights.origin;
      _type = product.productType;
      final version = product.currentVersion;
      _Step step;
      if (!product.isDraft) {
        step = _Step.submitted;
      } else if (version == null || !version.isReady) {
        step = _Step.upload;
      } else if (rights.origin == null) {
        step = _Step.rights;
      } else {
        step = _Step.submit;
      }
      setState(() => _loading = false);
      await _enter(step);
    } on ApiFailure catch (failure) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _loadFailure = failure;
      });
    }
  }

  Future<void> _enter(_Step step) async {
    setState(() {
      _step = step;
      _error = null;
    });
    switch (step) {
      case _Step.upload:
        _syncFileFlow();
      case _Step.rights:
        if (_policy == null) await _loadPolicy();
      case _Step.evidence:
        _evidenceFlow ??= _newEvidenceFlow();
        if (_rights == null) await _refreshRights();
      case _Step.submit:
        if (_rights == null) await _refreshRights();
      default:
        break;
    }
  }

  Future<void> _loadPolicy() async {
    try {
      final policy = await _repo.declarationPolicy();
      if (mounted) setState(() => _policy = policy);
    } on ApiFailure catch (failure) {
      if (mounted) setState(() => _error = SellText.of(failure));
    }
  }

  Future<void> _refreshRights() async {
    final product = _product;
    if (product == null) return;
    try {
      final rights = await _repo.rights(product.productId);
      if (mounted) setState(() => _rights = rights);
    } on ApiFailure {
      // The step keeps what it showed; the next action re-reads it.
    }
  }

  // ---- steps 1–3: the product ----------------------------------------------------------
  void _addTag() {
    final tag = _tagInput.text.trim().toLowerCase();
    if (tag.isEmpty || _tags.contains(tag) || _tags.length >= ProductLimits.tags) return;
    setState(() {
      _tags.add(tag);
      _tagInput.clear();
    });
  }

  Future<void> _createProduct() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final product = await _repo.createProduct(
        productType: _type!,
        title: _title.text.trim(),
        description: _description.text.trim(),
        tags: List.of(_tags),
        action: _createKey.next(),
      );
      _createKey.settle();
      ref.invalidate(myProductsProvider);
      if (!mounted) return;
      setState(() {
        _product = product;
        _busy = false;
      });
      await _enter(_Step.upload);
    } on ApiFailure catch (failure) {
      _createKey.settle(failure);
      if (mounted) {
        setState(() {
          _busy = false;
          _error = SellText.of(failure);
        });
      }
    }
  }

  // ---- step 4: the file ----------------------------------------------------------------
  void _syncFileFlow() {
    final product = _product!;
    _fileFlow ??= UploadFlow(
      picker: ref.read(documentPickerProvider),
      uploader: ref.read(fileUploaderProvider),
      mimeTypes: ProductFileHint.mimeTypes,
      maxBytes: ProductFileHint.maxBytes,
      issueTicket: (file, action) => _repo.uploadTicket(
        productId: product.productId,
        purpose: UploadPurpose.productFile,
        fileName: file.name,
        contentType: file.contentType,
        sizeBytes: file.sizeBytes,
        action: action,
      ),
    );
    final version = product.currentVersion;
    if (version != null && _fileFlow!.state == EvidenceState.empty) {
      _fileFlow!.serverStatus(version.status, reason: version.rejectionReason);
      if (version.isProcessing) _startPolling();
    }
  }

  Future<void> _pickFile() async {
    _poll?.cancel();
    final uploadId = await _fileFlow!.pickAndUpload();
    if (uploadId != null) await _claimVersion(uploadId);
  }

  Future<void> _retryFile() async {
    final flow = _fileFlow!;
    final uploaded = flow.uploadedId;
    if (uploaded != null && flow.state == EvidenceState.failed) {
      await _claimVersion(uploaded);
      return;
    }
    final uploadId = await flow.retry();
    if (uploadId != null) await _claimVersion(uploadId);
  }

  Future<void> _claimVersion(String uploadId) async {
    final product = _product!;
    try {
      final version = await _repo.addVersion(
        productId: product.productId,
        uploadId: uploadId,
        action: _versionKey.next(),
      );
      _versionKey.settle();
      _fileFlow!.serverStatus(version.status, reason: version.rejectionReason);
      _startPolling();
    } on ApiFailure catch (failure) {
      _versionKey.settle(failure);
      _fileFlow!.claimFailed(SellText.of(failure));
    }
  }

  void _startPolling() {
    _poll?.cancel();
    _polls = 0;
    setState(() => _pollStopped = false);
    _poll = Timer.periodic(_pollEvery, (_) => unawaited(_checkFile()));
  }

  Future<void> _checkFile() async {
    final product = _product;
    if (product == null || !mounted) return;
    _polls++;
    try {
      final fresh = await _repo.product(product.productId);
      if (!mounted) return;
      setState(() => _product = fresh);
      final version = fresh.currentVersion;
      if (version == null) return;
      _fileFlow?.serverStatus(version.status, reason: version.rejectionReason);
      if (!version.isProcessing) {
        _poll?.cancel();
        if (version.isReady) ref.invalidate(myProductsProvider);
        return;
      }
    } on ApiFailure {
      // Keep checking; the card stays in "Checking file".
    }
    if (_polls >= _maxPolls) {
      _poll?.cancel();
      _fileFlow?.stillChecking();
      if (mounted) setState(() => _pollStopped = true);
    }
  }

  bool get _fileReady => _product?.currentVersion?.isReady ?? false;

  // ---- steps 5–6: rights ---------------------------------------------------------------
  Future<void> _declare({LicensedResaleClaims? claims}) async {
    final policy = _policy;
    final product = _product!;
    final origin = _origin!;
    if (policy == null) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final rights = await _repo.declare(
        productId: product.productId,
        origin: origin,
        declarationVersion: policy.version,
        claims: claims,
        action: _declareKey.next(),
      );
      _declareKey.settle();
      if (!mounted) return;
      setState(() {
        _rights = rights;
        _busy = false;
      });
      await _enter(_Step.submit);
    } on ApiFailure catch (failure) {
      _declareKey.settle(failure);
      if (!mounted) return;
      setState(() {
        _busy = false;
        _error = SellText.of(failure);
      });
      // A changed declaration text must be read again (409).
      if (failure.kind == ApiFailureKind.conflict) {
        setState(() => _policy = null);
        await _loadPolicy();
      }
    }
  }

  String? _optional(TextEditingController controller) {
    final text = controller.text.trim();
    return text.isEmpty ? null : text;
  }

  LicensedResaleClaims get _claims => LicensedResaleClaims(
    rightsHolder: _optional(_holder),
    licenceId: _optional(_licenceId),
    licenceName: _optional(_licenceName),
    resaleAllowed: _resaleAllowed,
    transferAllowed: _transferAllowed,
    expiresOn: _expiry == null
        ? null
        : '${_expiry!.year.toString().padLeft(4, '0')}-${_expiry!.month.toString().padLeft(2, '0')}-'
              '${_expiry!.day.toString().padLeft(2, '0')}',
  );

  UploadFlow _newEvidenceFlow() {
    final product = _product!;
    return UploadFlow(
      picker: ref.read(documentPickerProvider),
      uploader: ref.read(fileUploaderProvider),
      mimeTypes: EvidenceFileHint.mimeTypes,
      maxBytes: EvidenceFileHint.maxBytes,
      issueTicket: (file, action) => _repo.uploadTicket(
        productId: product.productId,
        purpose: UploadPurpose.rightsEvidence,
        fileName: file.name,
        contentType: file.contentType,
        sizeBytes: file.sizeBytes,
        action: action,
      ),
    );
  }

  Future<void> _pickEvidence() async {
    final uploadId = await _evidenceFlow!.pickAndUpload();
    if (uploadId != null) await _claimEvidence(uploadId);
  }

  Future<void> _retryEvidence() async {
    final pending = _pendingEvidenceUpload;
    if (pending != null) {
      await _claimEvidence(pending);
      return;
    }
    final uploadId = await _evidenceFlow!.retry();
    if (uploadId != null) await _claimEvidence(uploadId);
  }

  Future<void> _claimEvidence(String uploadId) async {
    final product = _product!;
    _pendingEvidenceUpload = uploadId;
    try {
      final evidence = await _repo.addEvidence(
        productId: product.productId,
        uploadId: uploadId,
        type: _evidenceType,
        action: _evidenceKey.next(),
      );
      _evidenceKey.settle();
      _pendingEvidenceUpload = null;
      _evidenceFlow!.serverStatus(evidence.status == 'PENDING' ? 'PROCESSING' : evidence.status);
      await _refreshRights();
    } on ApiFailure catch (failure) {
      _evidenceKey.settle(failure);
      if (!failure.retryable) _pendingEvidenceUpload = null;
      _evidenceFlow!.claimFailed(SellText.of(failure));
    }
  }

  Future<void> _pickExpiry() async {
    final now = DateTime.now();
    final picked = await showDatePicker(
      context: context,
      initialDate: _expiry ?? now,
      firstDate: DateTime(now.year - 30),
      lastDate: DateTime(now.year + 50),
      helpText: 'Licence expiry',
    );
    if (picked != null && mounted) setState(() => _expiry = picked);
  }

  // ---- step 7: submit ------------------------------------------------------------------
  Future<void> _submit() async {
    final product = _product!;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final submitted = await _repo.submit(product.productId, action: _submitKey.next());
      _submitKey.settle();
      ref.invalidate(myProductsProvider);
      if (!mounted) return;
      // D-118: only a claimed licence waits for review; anything else goes straight to its price.
      if (submitted.status == 'APPROVED') {
        context.pushReplacement(Routes.sellCreateListing(submitted.productId));
        return;
      }
      setState(() {
        _product = submitted;
        _submittedHere = true;
        _busy = false;
      });
      await _enter(_Step.submitted);
    } on ApiFailure catch (failure) {
      _submitKey.settle(failure);
      if (mounted) {
        setState(() {
          _busy = false;
          _error = SellText.of(failure);
        });
      }
    }
  }

  // ---- navigation ----------------------------------------------------------------------
  void _leave() => context.canPop() ? context.pop() : context.go(Routes.sell);

  Future<void> _close() async {
    if (_step == _Step.submitted || (_product == null && _type == null)) {
      _leave();
      return;
    }
    final created = _product != null;
    final leave = await showStConfirmDialog(
      context,
      title: 'Leave this listing?',
      message: created
          ? 'Your draft is kept. Continue it later from My products.'
          : "What you entered on these steps isn't saved.",
      confirmLabel: 'Leave',
      cancelLabel: 'Stay',
      destructive: !created,
    );
    if (leave && mounted) _leave();
  }

  VoidCallback? get _back => switch (_step) {
    _Step.name => () => unawaited(_enter(_Step.type)),
    _Step.details => () => unawaited(_enter(_Step.name)),
    _Step.rights => () => unawaited(_enter(_Step.upload)),
    _Step.evidence => () => unawaited(_enter(_Step.rights)),
    _Step.submit => () => unawaited(_enter(_origin == RightsOrigin.licensedResale ? _Step.evidence : _Step.rights)),
    _ => null,
  };

  // ---- build -------------------------------------------------------------------------
  @override
  Widget build(BuildContext context) {
    if (_loading || _loadFailure != null) {
      return ClayScope(
        child: Scaffold(
          appBar: StSubPageTopBar(
            title: 'New listing',
            leadingIcon: Symbols.close_rounded,
            leadingLabel: 'Close',
            onLeading: _leave,
          ),
          body: _loadFailure == null
              ? const Padding(padding: EdgeInsets.all(Space.s4), child: DelayedSpinner())
              : ListView(
                  padding: EdgeInsets.symmetric(horizontal: sellSideMargin(context)),
                  children: [
                    if (FailureText.isOffline(_loadFailure!))
                      StOfflineState(onRetry: () => _resume(widget.productId!))
                    else
                      StErrorState(onRetry: () => _resume(widget.productId!), message: FailureText.of(_loadFailure!)),
                  ],
                ),
        ),
      );
    }
    if (_step == _Step.submitted && widget.productId != null && _product != null && !_submittedHere) {
      return _ProductStatusView(product: _product!, onClose: _leave);
    }
    return WizardFrame(
      step: _step.number,
      stepLabel: _step.label,
      title: _step.title,
      intro: _intro,
      onClose: _close,
      onBack: _busy ? null : _back,
      primary: _primary,
      child: _content(context),
    );
  }

  String? get _intro => switch (_step) {
    _Step.type => 'Choose the type that fits your product best.',
    _Step.details => 'Buyers read this on the product page. Add up to ${ProductLimits.tags} tags.',
    _Step.upload => 'The file is checked on the server before anyone can buy it.',
    _Step.rights => 'Choose the statement that is true for this product.',
    _Step.evidence => 'Tell us about the licence that lets you resell this product.',
    _Step.submit => 'STrading checks the product and its rights before it can be listed.',
    _ => null,
  };

  Widget? get _primary {
    Widget button(String label, Future<void> Function()? onPressed) =>
        StButton(label: label, expand: true, loading: _busy, onPressed: _busy || onPressed == null ? null : onPressed);
    return switch (_step) {
      _Step.type => button('Continue', _type == null ? null : () => _enter(_Step.name)),
      _Step.name => button('Continue', _title.text.trim().isEmpty ? null : () => _enter(_Step.details)),
      _Step.details => button('Continue', _createProduct),
      _Step.upload => button('Continue', _fileReady ? () => _enter(_Step.rights) : null),
      _Step.rights => button(
        'Continue',
        _origin == null || _policy == null
            ? null
            : () async {
                if (_origin == RightsOrigin.licensedResale) {
                  await _enter(_Step.evidence);
                } else {
                  await _declare();
                }
              },
      ),
      _Step.evidence => button('Continue', () => _declare(claims: _claims)),
      _Step.submit => button('Submit', _submit),
      _Step.submitted => StButton(label: 'Done', expand: true, onPressed: _leave),
    };
  }

  Widget _content(BuildContext context) {
    final colors = AppColors.of(context);
    final error = _error == null
        ? null
        : Padding(
            padding: const EdgeInsets.only(top: Space.s3),
            child: InlineError(_error!),
          );
    switch (_step) {
      case _Step.type:
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            for (final code in kProductTypes) ...[
              StSelectCard(
                title: productTypeDisplay(code).label,
                icon: productTypeDisplay(code).icon,
                selected: _type == code,
                onTap: () => setState(() => _type = code),
              ),
              const SizedBox(height: Space.s2),
            ],
          ],
        );
      case _Step.name:
        return StTextField(
          label: 'Product name',
          controller: _title,
          autofocus: true,
          helper: 'Up to ${ProductLimits.title} characters.',
          inputFormatters: [LengthLimitingTextInputFormatter(ProductLimits.title)],
          textInputAction: TextInputAction.next,
          onChanged: (_) => setState(() {}),
          onSubmitted: (_) {
            if (_title.text.trim().isNotEmpty) unawaited(_enter(_Step.details));
          },
        );
      case _Step.details:
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            StTextField(
              label: 'Description',
              controller: _description,
              minLines: 4,
              maxLines: 10,
              keyboardType: TextInputType.multiline,
              inputFormatters: [LengthLimitingTextInputFormatter(ProductLimits.description)],
              helper: 'Optional. Up to ${ProductLimits.description} characters.',
            ),
            const SizedBox(height: Space.s5),
            Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                Expanded(
                  child: StTextField(
                    label: 'Tag',
                    controller: _tagInput,
                    inputFormatters: [LengthLimitingTextInputFormatter(ProductLimits.tag)],
                    enabled: _tags.length < ProductLimits.tags,
                    textInputAction: TextInputAction.done,
                    onSubmitted: (_) => _addTag(),
                  ),
                ),
                const SizedBox(width: Space.s2),
                StButton.secondary(label: 'Add tag', onPressed: _tags.length < ProductLimits.tags ? _addTag : null),
              ],
            ),
            if (_tags.isNotEmpty) ...[
              const SizedBox(height: Space.s3),
              Wrap(
                spacing: Space.s2,
                runSpacing: Space.s2,
                children: [
                  for (final tag in _tags)
                    StButton.tonal(
                      label: tag,
                      icon: Symbols.close_rounded,
                      semanticLabel: 'Remove tag $tag',
                      flat: true,
                      onPressed: () => setState(() => _tags.remove(tag)),
                    ),
                ],
              ),
              const SizedBox(height: Space.s1),
              Para(
                '${_tags.length} of ${ProductLimits.tags} tags · tap a tag to remove it.',
                style: AppType.caption.copyWith(color: colors.textTertiary),
              ),
            ],
            ?error,
          ],
        );
      case _Step.upload:
        final flow = _fileFlow!;
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _ProductSummaryLine(product: _product!),
            const SizedBox(height: Space.s4),
            UploadCardView(
              flow: flow,
              title: 'Choose the product file',
              hint: ProductFileHint.text,
              onPick: _pickFile,
              onRetry: _retryFile,
            ),
            if (_pollStopped && !_fileReady) ...[
              const SizedBox(height: Space.s2),
              Align(
                alignment: Alignment.centerRight,
                child: StButton.text(label: 'Check again', onPressed: _startPolling),
              ),
            ],
          ],
        );
      case _Step.rights:
        final policy = _policy;
        if (policy == null) {
          return _error == null
              ? const DelayedSpinner()
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    InlineError(_error!),
                    Align(
                      alignment: Alignment.centerLeft,
                      child: StButton.text(label: 'Retry', onPressed: _loadPolicy),
                    ),
                  ],
                );
        }
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            for (final origin in RightsOrigin.values) ...[
              StSelectCard(
                title: origin.choice,
                description: origin == RightsOrigin.original ? policy.originalText : policy.licensedResaleText,
                selected: _origin == origin,
                onTap: _busy ? null : () => setState(() => _origin = origin),
              ),
              const SizedBox(height: Space.s3),
            ],
            ?error,
          ],
        );
      case _Step.evidence:
        return _evidenceContent(context, error);
      case _Step.submit:
        final product = _product!;
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            StCard(
              child: StDefinitionList(
                entries: [
                  ('Product type', productTypeDisplay(product.productType).label),
                  ('Name', product.title),
                  ('File', _fileReady ? UploadText.ready : UploadText.checking),
                  ('Rights', _origin?.choice ?? '—'),
                ],
              ),
            ),
            const SizedBox(height: Space.s3),
            Para(
              "After you submit, the product and its rights can't be changed while moderation checks them.",
              style: AppType.bodyM.copyWith(color: colors.textSecondary),
            ),
            ?error,
          ],
        );
      case _Step.submitted:
        return StStateBlock(
          motif: SpotMotif.seal,
          title: WizardText.submitted,
          message: WizardText.submittedNext,
          action: StButton.secondary(label: 'My products', onPressed: () => context.go(Routes.sellProducts)),
        );
    }
  }

  Widget _evidenceContent(BuildContext context, Widget? error) {
    final colors = AppColors.of(context);
    final evidence = _rights?.evidence ?? const <RightsEvidence>[];
    // Each option names its question, so it reads on its own (TalkBack).
    Widget yesNo(String question, (String, String) options, bool? value, ValueChanged<bool> onChanged) => Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Para(question, style: AppType.labelM.copyWith(color: colors.textSecondary)),
        StRadioRow(label: options.$1, selected: value == true, onTap: () => onChanged(true)),
        StRadioRow(label: options.$2, selected: value == false, onTap: () => onChanged(false)),
      ],
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        StBanner(
          family: StatusFamily.warning,
          icon: Symbols.warning_rounded,
          message: 'These are not sufficient proof of resale rights: ${WizardText.notSufficient.join(', ')}.',
        ),
        const SizedBox(height: Space.s5),
        StTextField(
          label: 'Original rights holder',
          controller: _holder,
          inputFormatters: [LengthLimitingTextInputFormatter(ProductLimits.externalText)],
        ),
        const SizedBox(height: Space.s4),
        StTextField(
          label: 'Source licence ID',
          controller: _licenceId,
          inputFormatters: [LengthLimitingTextInputFormatter(ProductLimits.externalText)],
        ),
        const SizedBox(height: Space.s4),
        StTextField(
          label: 'Licence type',
          controller: _licenceName,
          helper: 'The name of the licence, as the rights holder states it.',
          inputFormatters: [LengthLimitingTextInputFormatter(ProductLimits.externalText)],
        ),
        const SizedBox(height: Space.s4),
        yesNo(
          'Does the licence permit resale?',
          ('Yes, it permits resale', 'No, it does not permit resale'),
          _resaleAllowed,
          (v) => setState(() => _resaleAllowed = v),
        ),
        const SizedBox(height: Space.s2),
        yesNo(
          'Is the licence transferable?',
          ('Yes, it is transferable', 'No, it is not transferable'),
          _transferAllowed,
          (v) => setState(() => _transferAllowed = v),
        ),
        const SizedBox(height: Space.s2),
        StListRow(
          title: 'Licence expiry',
          subtitle: _expiry == null ? 'Optional · no expiry entered' : _claims.expiresOn,
          leading: const StIconTile(icon: Symbols.event_rounded),
          onTap: _pickExpiry,
          semanticLabel: _expiry == null
              ? 'Licence expiry, optional, not entered'
              : 'Licence expiry ${_claims.expiresOn}',
        ),
        const SizedBox(height: Space.s5),
        Semantics(
          container: true,
          header: true,
          child: Text('Evidence', style: AppType.titleM.copyWith(color: colors.textPrimary)),
        ),
        const SizedBox(height: Space.s1),
        Para(
          'Evidence helps moderation; it is never proof by itself.',
          style: AppType.bodyM.copyWith(color: colors.textSecondary),
        ),
        for (final item in evidence)
          StListRow(
            title: EvidenceType.labelOf(item.evidenceType),
            subtitle: switch (item.status) {
              'CLEAN' => UploadText.ready,
              'REJECTED' => UploadText.rejection(item.rejectionReason),
              'FAILED' => UploadText.processingFailed,
              _ => UploadText.checking,
            },
            leading: const StIconTile(icon: Symbols.description_rounded),
          ),
        const SizedBox(height: Space.s3),
        Para('Evidence type', style: AppType.labelM.copyWith(color: colors.textSecondary)),
        for (final type in EvidenceType.values)
          StRadioRow(
            label: type.label,
            selected: _evidenceType == type,
            onTap: _evidenceFlow?.busy ?? false ? null : () => setState(() => _evidenceType = type),
          ),
        const SizedBox(height: Space.s2),
        UploadCardView(
          flow: _evidenceFlow!,
          title: 'Add an evidence file',
          hint: EvidenceFileHint.text,
          onPick: _pickEvidence,
          onRetry: _retryEvidence,
        ),
        ?error,
      ],
    );
  }
}

/// A product the seller already submitted, opened from My products: its moderation
/// state from the server and what comes next (state spec §5).
class _ProductStatusView extends StatelessWidget {
  const _ProductStatusView({required this.product, required this.onClose});

  final SellerProduct product;
  final VoidCallback onClose;

  @override
  Widget build(BuildContext context) {
    final approved = product.isApproved;
    final pill = productStatusPill(product.status, product.moderationStatus);
    return ClayScope(
      child: Scaffold(
        appBar: StSubPageTopBar(
          title: product.title,
          leadingIcon: Symbols.arrow_back_rounded,
          leadingLabel: 'Back',
          onLeading: onClose,
        ),
        body: StFullScreenState(
          motif: approved ? SpotMotif.seal : SpotMotif.shelf,
          title: switch (product.moderationStatus) {
            'APPROVED' => 'Approved',
            'PENDING' => 'In moderation',
            'REJECTED' => 'Not approved',
            _ => pill.label,
          },
          message: approved
              ? 'Set the price, choose a payment destination and publish it.'
              : product.moderationStatus == 'PENDING'
              ? "You'll be notified when moderation finishes."
              : 'This product cannot be listed.',
          extra: Center(child: pill.pill()),
          action: approved
              ? StButton(
                  label: 'Create listing',
                  expand: true,
                  onPressed: () => context.pushReplacement(Routes.sellCreateListing(product.productId)),
                )
              : StButton.secondary(label: 'Back', onPressed: onClose),
        ),
      ),
    );
  }
}

/// The product's moderation pill (state spec §5): Not submitted, In moderation,
/// Approved, Not approved; other product states keep a neutral pill.
PillSpec productStatusPill(String status, String moderationStatus) {
  if (status == 'DRAFT') {
    return const PillSpec('Draft', StatusFamily.neutral, Symbols.edit_note_rounded);
  }
  return switch (moderationStatus) {
    'PENDING' => const PillSpec('In moderation', StatusFamily.warning, Symbols.pending_actions_rounded),
    'APPROVED' when status == 'APPROVED' => const PillSpec(
      'Approved',
      StatusFamily.verified,
      Symbols.check_circle_rounded,
    ),
    'REJECTED' => const PillSpec('Not approved', StatusFamily.error, Symbols.cancel_rounded),
    _ => switch (status) {
      'FROZEN' => const PillSpec('Frozen', StatusFamily.frozen, Symbols.ac_unit_rounded),
      'SUSPENDED' => const PillSpec('Suspended', StatusFamily.frozen, Symbols.pause_circle_rounded),
      'REMOVED' => const PillSpec('Removed', StatusFamily.error, Symbols.delete_forever_rounded),
      _ => const PillSpec('Not submitted', StatusFamily.neutral, Symbols.edit_note_rounded),
    },
  };
}

class _ProductSummaryLine extends StatelessWidget {
  const _ProductSummaryLine({required this.product});

  final SellerProduct product;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final type = productTypeDisplay(product.productType);
    return MergeSemantics(
      child: Row(
        children: [
          StIconTile(icon: type.icon),
          const SizedBox(width: Space.s3),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(product.title, style: AppType.titleS.copyWith(color: colors.textPrimary)),
                Text(type.label, style: AppType.caption.copyWith(color: colors.textTertiary)),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// A short loading indicator that appears only after the skeleton delay.
class DelayedSpinner extends StatefulWidget {
  const DelayedSpinner({super.key});

  @override
  State<DelayedSpinner> createState() => _DelayedSpinnerState();
}

class _DelayedSpinnerState extends State<DelayedSpinner> {
  Timer? _timer;
  bool _visible = false;

  @override
  void initState() {
    super.initState();
    _timer = Timer(AppMotion.skeletonDelay, () {
      if (mounted) setState(() => _visible = true);
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Semantics(
    label: 'Loading',
    liveRegion: true,
    child: _visible
        ? const Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              StSkeleton(width: 220, height: 16),
              SizedBox(height: Space.s3),
              StSkeleton(height: 56),
              SizedBox(height: Space.s3),
              StSkeleton(height: 56),
            ],
          )
        : const SizedBox(height: Space.s12),
  );
}
