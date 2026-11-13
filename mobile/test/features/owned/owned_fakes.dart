import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:strading/core/media/protected_player.dart';
import 'package:strading/core/media/protected_store.dart';

import '../auth/auth_fakes.dart';
import '../marketplace/market_fakes.dart';

/// Owned Things bodies shaped exactly like the consumer contract (backend/openapi/api-v1.json).
const String licenceA = 'LIC-AAAAAAAAAAAA';
const String licenceB = 'LIC-BBBBBBBBBBBB';
const String sessionA = 'CSN-AAAAAAAAAAAA';
const String account = 'USR-ABCDEFGHJKMN';

String sha256Hex(List<int> bytes) => sha256.convert(bytes).toString();

Map<String, Object?> ownedItem({
  String licence = licenceA,
  String title = 'Sunset over the ghats',
  String type = 'PHOTO',
  String access = 'ACTIVE',
  String status = 'ACTIVE',
  bool canOpen = true,
  String delivery = 'PENDING',
}) => {
  'license_id': licence,
  'product_id': 'PRD-AAAAAAAAAAAA',
  'title': title,
  'product_type': type,
  'content_version_id': 'VER-AAAAAAAAAAAA',
  'access_status': access,
  'licence_status': status,
  'acquired_at': '2026-10-04T07:29:50Z',
  'can_open': canOpen,
  'delivery_status': delivery,
};

Map<String, Object?> viewerPolicy({bool offline = true}) => {
  'online_authorization_required': !offline,
  'offline_viewing_allowed': offline,
  'screenshots_allowed': false,
  'screen_recording_allowed': false,
  'download_allowed': false,
  'share_allowed': false,
  'export_allowed': false,
  'open_with_allowed': false,
};

Map<String, Object?> ownedPage(List<Map<String, Object?>> items) => {
  'items': items,
  'next_cursor': null,
  'viewer': viewerPolicy(),
};

Map<String, Object?> contentSession(List<int> bytes, {String mime = 'image/png', String session = sessionA}) => {
  'session_id': session,
  'license_id': licenceA,
  'expires_at': '2026-10-06T12:10:00Z',
  'files': [
    {
      'index': 1,
      'mime_type': mime,
      'size_bytes': bytes.length,
      'sha256': sha256Hex(bytes),
      'content_url': '/v1/content-sessions/$session/files/1',
    },
  ],
  'viewer': viewerPolicy(),
};

Map<String, Object?> licenceDetail({bool resale = false, bool? eligible, String? listing}) => {
  'license_id': licenceA,
  'licence_type_code': resale ? 'PERSONAL_RESALE' : 'PERSONAL_NO_RESALE',
  'licence_version': 1,
  'status': 'ACTIVE',
  'issued_at': '2026-10-04T07:29:50Z',
  'resale_allowed': resale,
  'transfer_allowed': resale,
  'resale_eligible': eligible ?? (resale && listing == null),
  'active_listing_id': listing,
  'permitted_actions': ['VIEW'],
  'product_id': 'PRD-AAAAAAAAAAAA',
  'product_title': 'Sunset over the ghats',
  'product_version_id': 'VER-AAAAAAAAAAAA',
  'product_version_no': 1,
  'product_file_hash': null,
  'licence_hash': null,
  'platform_terms_version': null,
};

http.Response http200(List<int> bytes, {int status = 200}) =>
    http.Response.bytes(bytes, status, headers: {'content-type': 'application/octet-stream'});

/// Wires the Owned Things endpoints; the file's bytes are served with byte ranges.
void owned(
  FakeBackend backend, {
  List<Map<String, Object?>>? items,
  List<int>? bytes,
  List<int>? servedBytes,
  bool resale = false,
}) {
  final content = bytes ?? pngBytes;
  final served = servedBytes ?? content;
  backend.on('/v1/owned-items', (_) => ok(ownedPage(items ?? [ownedItem()])));
  backend.on('/v1/owned-items/$licenceA/open-session', (_) => ok(contentSession(content)));
  backend.on('/v1/content-sessions/$sessionA/files/1', (request) {
    final range = RegExp(r'^bytes=(\d+)-(\d+)$').firstMatch(request.headers['Range'] ?? '');
    if (range == null) return http200(served);
    final start = int.parse(range.group(1)!);
    final end = int.parse(range.group(2)!);
    return http200(served.sublist(start, end + 1), status: 206);
  });
  backend.on('/v1/owned-items/$licenceA/delivery-receipt', (_) => ok(ownedItem(delivery: 'DELIVERED')));
  backend.on(
    '/v1/owned-items/$licenceA/sync-access',
    (_) => ok({
      'license_id': licenceA,
      'access_status': 'ACTIVE',
      'licence_status': 'ACTIVE',
      'purge_required': false,
      'checked_at': '2026-10-06T12:00:00Z',
    }),
  );
  backend.on('/v1/licenses/$licenceA', (_) => ok(licenceDetail(resale: resale)));
  backend.on(
    '/v1/licenses/$licenceA/certificate',
    (_) => ok({
      'certificate_url': '/v1/certificate-grants/CRT-AAAAAAAAAAAA/document',
      'expires_at': '2026-10-06T12:05:00Z',
    }),
  );
  backend.on('/v1/certificate-grants/CRT-AAAAAAAAAAAA/document', (_) => http200(utf8.encode('%PDF-1.4 cert')));
}

/// The in-memory protected store: it checks length and SHA-256 like the native store and
/// keeps nothing until commit; it records every call for the tests.
class FakeProtectedStore implements ProtectedMediaStore {
  final Map<String, Map<int, Uint8List>> items = {}; // "account|licence" → index → bytes
  final Map<String, String> metas = {};
  final Map<String, String> libraries = {};
  final List<String> calls = [];
  final Map<String, _Writer> _writers = {};
  int purges = 0;
  bool noSpace = false;
  int _next = 0;

  String _key(String account, String licence) => '$account|$licence';

  @override
  Future<String> begin({required String account, required String licence, required int totalBytes}) async {
    calls.add('begin');
    if (noSpace) throw const ProtectedStoreFailure(ProtectedStoreFailureKind.noSpace);
    final id = 'w${_next++}';
    _writers[id] = _Writer(account, licence);
    return id;
  }

  @override
  Future<void> beginFile(
    String writer, {
    required int index,
    required String mimeType,
    required int size,
    required String sha256,
  }) async {
    final w = _writers[writer]!;
    w.current = BytesBuilder();
    w.spec = (index, size, sha256, mimeType);
  }

  @override
  Future<void> append(String writer, Uint8List bytes) async {
    final w = _writers[writer]!;
    w.current!.add(bytes);
    if (w.current!.length > w.spec!.$2) throw const ProtectedStoreFailure(ProtectedStoreFailureKind.mismatch);
  }

  @override
  Future<void> finishFile(String writer) async {
    final w = _writers[writer]!;
    final bytes = w.current!.takeBytes();
    if (bytes.length != w.spec!.$2 || sha256Hex(bytes) != w.spec!.$3) {
      _writers.remove(writer);
      throw const ProtectedStoreFailure(ProtectedStoreFailureKind.mismatch);
    }
    w.files[w.spec!.$1] = bytes;
    w.mimes[w.spec!.$1] = w.spec!.$4;
  }

  @override
  Future<void> commit(String writer, Map<String, Object?> meta) async {
    final w = _writers.remove(writer)!;
    calls.add('commit');
    items[_key(w.account, w.licence)] = w.files;
    mimes[_key(w.account, w.licence)] = w.mimes;
    metas[_key(w.account, w.licence)] = jsonEncode(meta);
  }

  final Map<String, Map<int, String>> mimes = {};

  @override
  Future<void> abort(String writer) async {
    calls.add('abort');
    _writers.remove(writer);
  }

  @override
  Future<Set<String>> available(String account, List<String> licences) async =>
      licences.where((l) => items.containsKey(_key(account, l))).toSet();

  @override
  Future<StoredItem?> info(String account, String licence) async {
    final files = items[_key(account, licence)];
    if (files == null) return null;
    return StoredItem(
      files: [
        for (final e in files.entries)
          StoredFile(index: e.key, mimeType: mimes[_key(account, licence)]![e.key]!, size: e.value.length),
      ],
      meta: metas[_key(account, licence)]!,
    );
  }

  @override
  Future<Uint8List> readAll(String account, String licence, int index) async {
    calls.add('readAll');
    final bytes = items[_key(account, licence)]?[index];
    if (bytes == null) throw const ProtectedStoreFailure(ProtectedStoreFailureKind.tampered);
    return bytes;
  }

  @override
  Future<void> delete(String account, String licence) async {
    calls.add('delete');
    items.remove(_key(account, licence));
  }

  @override
  Future<void> saveLibrary(String account, String json) async => libraries[account] = json;

  @override
  Future<String?> loadLibrary(String account) async => libraries[account];

  @override
  Future<void> purgeAll() async {
    purges++;
    items.clear();
    libraries.clear();
    metas.clear();
  }
}

class _Writer {
  _Writer(this.account, this.licence);

  final String account;
  final String licence;
  final Map<int, Uint8List> files = {};
  final Map<int, String> mimes = {};
  BytesBuilder? current;
  (int, int, String, String)? spec;
}

class FakePlayerFactory implements ProtectedPlayerFactory {
  final List<String> created = [];
  FakePlayer? last;

  @override
  Future<ProtectedPlayer> create({
    required String account,
    required String licence,
    required int index,
    required bool video,
  }) async {
    created.add('$account|$licence|$index|$video');
    return last = FakePlayer(video ? 7 : null);
  }
}

class FakePlayer implements ProtectedPlayer {
  FakePlayer(this.textureId);

  @override
  final int? textureId;
  final ValueNotifier<PlayerState> _state = ValueNotifier(
    const PlayerState(ready: true, buffering: false, duration: Duration(minutes: 3), width: 1280, height: 720),
  );
  final List<String> calls = [];

  @override
  ValueListenable<PlayerState> get state => _state;

  @override
  Future<void> play() async => calls.add('play');

  @override
  Future<void> pause() async => calls.add('pause');

  @override
  Future<void> seekTo(Duration position) async => calls.add('seek ${position.inSeconds}');

  @override
  Future<void> dispose() async => calls.add('dispose');
}
