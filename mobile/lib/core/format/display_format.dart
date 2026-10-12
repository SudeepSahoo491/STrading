/// Display formatting for values the server returns (C-14; UI_SPEC global rules).
/// Money is never formatted here: amounts always arrive as server display strings.
/// Dates are shown in IST as `4 Oct 2026` or `4 Oct 2026, 12:59 pm`.
library;

const List<String> _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/// India Standard Time has no daylight saving: UTC+05:30 all year.
const Duration _ist = Duration(hours: 5, minutes: 30);

DateTime _inIst(DateTime value) => value.toUtc().add(_ist);

/// `4 Oct 2026` (IST).
String formatDate(DateTime value) {
  final t = _inIst(value);
  return '${t.day} ${_months[t.month - 1]} ${t.year}';
}

/// `4 Oct 2026, 12:59 pm` (IST, no seconds; C-14).
String formatDateTime(DateTime value) {
  final t = _inIst(value);
  final hour = t.hour % 12 == 0 ? 12 : t.hour % 12;
  final minute = t.minute.toString().padLeft(2, '0');
  return '${formatDate(value)}, $hour:$minute ${t.hour < 12 ? 'am' : 'pm'}';
}

/// `4 Oct 2026, 12:59:50 pm` (IST with seconds: the Balance Record, UI_SPEC §9).
String formatDateTimeSeconds(DateTime value) {
  final t = _inIst(value);
  final hour = t.hour % 12 == 0 ? 12 : t.hour % 12;
  String two(int n) => n.toString().padLeft(2, '0');
  return '${formatDate(value)}, $hour:${two(t.minute)}:${two(t.second)} ${t.hour < 12 ? 'am' : 'pm'}';
}

/// A file size from the server's byte count: `820 KB`, `2.4 MB`.
String formatFileSize(int bytes) {
  if (bytes < 1024) return '$bytes B';
  const units = ['KB', 'MB', 'GB'];
  var value = bytes / 1024;
  var unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit++;
  }
  final text = value >= 10 || value == value.roundToDouble() ? value.round().toString() : value.toStringAsFixed(1);
  return '$text ${units[unit]}';
}

/// A readable name for the detected file type of the V1 upload allowlist (D-067);
/// any other type is shown as the server sent it.
String describeContentType(String contentType) => switch (contentType.toLowerCase()) {
  'image/jpeg' => 'JPEG image',
  'image/png' => 'PNG image',
  'image/webp' => 'WebP image',
  'image/svg+xml' => 'SVG image',
  'application/pdf' => 'PDF document',
  'video/mp4' => 'MP4 video',
  'video/x-matroska' => 'MKV video',
  'audio/mpeg' => 'MP3 audio',
  _ => contentType,
};

/// IDs are read character by character by TalkBack (design system §13).
String spellOut(String id) => id.split('').join(' ');
