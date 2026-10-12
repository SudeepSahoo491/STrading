/// Text fields and the OTP field (design system §10.4). Fields are inset wells with a
/// visible 3:1 outline; focus adds a 2 dp Cyprus border; an error adds a 2 dp True
/// Pink outline plus an icon and a True Pink Deep message. Labels sit above the
/// field and are always visible.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:material_symbols_icons/symbols.dart';

import '../tokens/colors.dart';
import '../tokens/spacing.dart';
import '../tokens/typography.dart';

class StTextField extends StatelessWidget {
  const StTextField({
    required this.label,
    this.controller,
    this.helper,
    this.errorText,
    this.prefixText,
    this.keyboardType,
    this.inputFormatters,
    this.monospace = false,
    this.enabled = true,
    this.autofillHints,
    this.onChanged,
    this.focusNode,
    this.autofocus = false,
    this.onSubmitted,
    this.textInputAction,
    this.minLines,
    this.maxLines = 1,
    this.sensitive = false,
    this.textCapitalization = TextCapitalization.none,
    super.key,
  });

  final String label;
  final TextEditingController? controller;
  final String? helper;
  final String? errorText;

  /// A fixed adornment such as "+91" or "₹".
  final String? prefixText;
  final TextInputType? keyboardType;
  final List<TextInputFormatter>? inputFormatters;

  /// Use the ID style (tabular, slashed zero) for UTRs and codes.
  final bool monospace;
  final bool enabled;
  final Iterable<String>? autofillHints;
  final ValueChanged<String>? onChanged;
  final FocusNode? focusNode;
  final bool autofocus;
  final ValueChanged<String>? onSubmitted;
  final TextInputAction? textInputAction;

  /// Multi-line fields (a report reason) pass more than one line.
  final int? minLines;
  final int? maxLines;

  /// Payment details (account numbers, UPI IDs): no suggestions, autocorrect or
  /// keyboard learning, so the keyboard keeps no copy (design system §10.4).
  final bool sensitive;
  final TextCapitalization textCapitalization;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    OutlineInputBorder border(Color color, double width) => OutlineInputBorder(
      borderRadius: Radii.input,
      borderSide: BorderSide(color: color, width: width),
    );
    final hasError = errorText != null && errorText!.isNotEmpty;
    // One node for the field with its helper or error, so neighbouring text never merges
    // into it (found on the device in SELL, D-096).
    return Semantics(
      container: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          // The visible label names the field; TalkBack reads it once, on the field.
          ExcludeSemantics(
            child: Text(label, style: AppType.labelM.copyWith(color: colors.textSecondary)),
          ),
          const SizedBox(height: 6),
          Semantics(
            label: label,
            child: TextField(
              controller: controller,
              focusNode: focusNode,
              enabled: enabled,
              keyboardType: keyboardType,
              inputFormatters: inputFormatters,
              autofillHints: autofillHints,
              onChanged: onChanged,
              autofocus: autofocus,
              onSubmitted: onSubmitted,
              textInputAction: textInputAction,
              minLines: minLines,
              maxLines: maxLines,
              autocorrect: !sensitive,
              enableSuggestions: !sensitive,
              enableIMEPersonalizedLearning: !sensitive,
              textCapitalization: textCapitalization,
              style: (monospace ? AppType.monoId.copyWith(fontSize: 16) : AppType.bodyL).copyWith(
                color: enabled ? colors.textPrimary : colors.textDisabled,
              ),
              decoration: InputDecoration(
                // The visible label above is the field's accessible name.
                labelText: null,
                semanticCounterText: '',
                filled: true,
                fillColor: colors.surfaceInset,
                isDense: false,
                constraints: const BoxConstraints(minHeight: Sizes.field),
                contentPadding: const EdgeInsets.symmetric(horizontal: Space.s4, vertical: Space.s4),
                // A fixed prefix ("+91", "₹") stays visible whether or not the field is
                // focused or empty (design system §10.4).
                prefixIcon: prefixText == null
                    ? null
                    : Padding(
                        padding: const EdgeInsets.only(left: Space.s4, right: Space.s1),
                        child: Text(
                          prefixText!,
                          style: AppType.bodyL.copyWith(color: colors.textSecondary, fontWeight: FontWeight.w500),
                        ),
                      ),
                prefixIconConstraints: const BoxConstraints(minWidth: 0, minHeight: 0),
                // Error: a 2 dp True Pink outline whether or not the field has focus.
                enabledBorder: hasError ? border(colors.errorOutline, 2) : border(colors.borderStrong, 1),
                disabledBorder: border(colors.surfaceInset, 1),
                focusedBorder: hasError ? border(colors.errorOutline, 2) : border(colors.focusRing, 2),
                errorText: null,
              ),
            ),
          ),
          if (hasError || helper != null) const SizedBox(height: 6),
          if (hasError)
            Semantics(
              liveRegion: true,
              child: Row(
                children: [
                  Icon(Symbols.error_rounded, size: 14, color: colors.errorText),
                  const SizedBox(width: Space.s1),
                  Expanded(
                    child: Text(errorText!, style: AppType.caption.copyWith(color: colors.errorText)),
                  ),
                ],
              ),
            )
          else if (helper != null)
            Text(helper!, style: AppType.caption.copyWith(color: colors.textTertiary)),
        ],
      ),
    );
  }
}

/// Six OTP boxes backed by one text field, so TalkBack reads one control. Supports
/// SMS Retriever / User Consent auto-fill through `oneTimeCode` (no READ_SMS, §66).
class StOtpField extends StatefulWidget {
  const StOtpField({
    required this.onCompleted,
    this.length = 6,
    this.errorText,
    this.onChanged,
    this.enabled = true,
    this.semanticLabel = 'Verification code',
    this.autofocus = false,
    super.key,
  });

  final int length;
  final ValueChanged<String> onCompleted;
  final String? errorText;
  final ValueChanged<String>? onChanged;
  final bool enabled;

  /// The accessible name of the single code field.
  final String semanticLabel;
  final bool autofocus;

  @override
  State<StOtpField> createState() => _StOtpFieldState();
}

class _StOtpFieldState extends State<StOtpField> {
  final TextEditingController _controller = TextEditingController();
  final FocusNode _focus = FocusNode();

  @override
  void initState() {
    super.initState();
    _focus.addListener(() => setState(() {}));
  }

  @override
  void dispose() {
    _controller.dispose();
    _focus.dispose();
    super.dispose();
  }

  void _onChanged(String value) {
    setState(() {});
    widget.onChanged?.call(value);
    if (value.length == widget.length) widget.onCompleted(value);
  }

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final text = _controller.text;
    final hasError = widget.errorText != null;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        Stack(
          children: [
            Row(
              children: [
                for (var i = 0; i < widget.length; i++) ...[
                  if (i > 0) const SizedBox(width: Space.s2),
                  _OtpBox(
                    digit: i < text.length ? text[i] : '',
                    active: _focus.hasFocus && i == text.length.clamp(0, widget.length - 1),
                    error: hasError,
                  ),
                ],
              ],
            ),
            Positioned.fill(
              child: Opacity(
                opacity: 0,
                // The invisible field is the one TalkBack control for the code.
                alwaysIncludeSemantics: true,
                child: TextField(
                  controller: _controller,
                  focusNode: _focus,
                  enabled: widget.enabled,
                  autofocus: widget.autofocus,
                  decoration: InputDecoration(
                    counterText: '',
                    border: InputBorder.none,
                    labelText: widget.semanticLabel,
                    semanticCounterText: '',
                  ),
                  keyboardType: TextInputType.number,
                  autofillHints: const [AutofillHints.oneTimeCode],
                  maxLength: widget.length,
                  inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                  showCursor: false,
                  enableInteractiveSelection: false,
                  onChanged: _onChanged,
                ),
              ),
            ),
          ],
        ),
        if (hasError) ...[
          const SizedBox(height: 6),
          Semantics(
            liveRegion: true,
            child: Text(widget.errorText!, style: AppType.caption.copyWith(color: colors.errorText)),
          ),
        ],
      ],
    );
  }
}

class _OtpBox extends StatelessWidget {
  const _OtpBox({required this.digit, required this.active, required this.error});

  final String digit;
  final bool active;
  final bool error;

  @override
  Widget build(BuildContext context) {
    final colors = AppColors.of(context);
    final borderColor = error ? colors.errorOutline : (active ? colors.focusRing : colors.borderStrong);
    return ExcludeSemantics(
      child: Container(
        width: 44,
        height: Sizes.field,
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: colors.surfaceInset,
          borderRadius: BorderRadius.circular(Radii.sm),
          border: Border.all(color: borderColor, width: (error || active) ? 2 : 1),
        ),
        child: Text(digit, style: AppType.monoId.copyWith(fontSize: 20, color: colors.textPrimary)),
      ),
    );
  }
}
