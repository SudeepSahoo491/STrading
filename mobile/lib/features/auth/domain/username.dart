/// The username rule (D-043): 3–30 characters, letters, numbers and "_", starting with
/// a letter. The app checks the format as the user types; availability (including
/// reserved names, Q-039/D-067) is decided by the backend only.
library;

abstract final class Username {
  static final RegExp pattern = RegExp(r'^[A-Za-z][A-Za-z0-9_]{2,29}$');

  /// UI_SPEC §2.
  static const String hint =
      "3–30 characters: letters, numbers and _. Must start with a letter. You can't change it later.";

  static bool isValid(String value) => pattern.hasMatch(value);
}
