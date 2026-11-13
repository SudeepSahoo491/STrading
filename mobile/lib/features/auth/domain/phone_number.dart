/// Indian mobile numbers for sign-in (A-001: India only, +91 fixed). The app only
/// shapes what the user typed into E.164 for the request; the backend validates and
/// normalizes the number and decides everything else.
library;

import 'package:flutter/services.dart';

abstract final class PhoneNumber {
  static const String countryCode = '+91';
  static const int nationalLength = 10;

  /// The 10-digit national number from user input: spaces, dashes and a pasted
  /// "+91", "91" or leading "0" are removed. Returns null when it is not 10 digits.
  static String? nationalDigits(String input) {
    var digits = input.replaceAll(RegExp(r'\D'), '');
    if (digits.length == 12 && digits.startsWith('91')) digits = digits.substring(2);
    if (digits.length == 11 && digits.startsWith('0')) digits = digits.substring(1);
    return digits.length == nationalLength ? digits : null;
  }

  static String toE164(String nationalDigits) => '$countryCode$nationalDigits';

  /// Only the last four digits are ever shown (UI_SPEC global rules, §3).
  static String masked(String nationalDigits) {
    final last4 = nationalDigits.length >= 4 ? nationalDigits.substring(nationalDigits.length - 4) : '';
    return 'XXXXXX$last4';
  }
}

/// Keeps the phone field to digits and turns a pasted international number into the
/// 10-digit national form.
class PhoneInputFormatter extends TextInputFormatter {
  const PhoneInputFormatter();

  @override
  TextEditingValue formatEditUpdate(TextEditingValue oldValue, TextEditingValue newValue) {
    var digits = newValue.text.replaceAll(RegExp(r'\D'), '');
    if (digits.length > PhoneNumber.nationalLength) {
      digits = PhoneNumber.nationalDigits(newValue.text) ?? digits.substring(0, PhoneNumber.nationalLength);
    }
    return TextEditingValue(
      text: digits,
      selection: TextSelection.collapsed(offset: digits.length),
    );
  }
}
