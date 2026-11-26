/// The tutorial (owner decision D-155, change request #21): up to three slots shown behind the
/// customer app's floating Tutorial button on Home. Each slot is a heading with an optional text
/// and an optional MP4 video; a slot appears in the app only once it has text or a video.
/// Members see a change the next time the app refreshes, with no app update.
///
/// Video flow: choose it on this phone → admin-api issues a short-lived upload link → the file
/// goes straight to private storage → saving the slot makes admin-api check it and show it. Every
/// change needs a fresh verification (password and authenticator) and is audited.
library;

import 'package:flutter/material.dart';

import '../core/api_client.dart';
import '../core/session.dart';
import '../core/video_picker.dart';
import '../design/theme.dart';
import '../design/widgets.dart';
import 'flow_steps.dart';
import 'generic_pages.dart';

const String _base = '/v1/admin/tutorials';

class TutorialsPage extends StatefulWidget {
  const TutorialsPage({
    required this.services,
    this.picker = const ChannelVideoPicker(),
    super.key,
  });

  final AppServices services;
  final VideoPicker picker;

  @override
  State<TutorialsPage> createState() => _TutorialsPageState();
}

class _TutorialsPageState extends State<TutorialsPage> {
  Map<String, dynamic>? _data;
  String? _error;
  int? _busySlot;
  double? _progress;
  String? _notice;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final data = await widget.services.session.call('GET', _base);
      if (mounted) setState(() => _data = data);
    } on SessionEnded {
      return;
    } on Object catch (error) {
      if (mounted) setState(() => _error = friendly(error));
    }
  }

  Future<void> _run(int slot, Future<Map<String, dynamic>?> Function() work, String done) async {
    setState(() {
      _busySlot = slot;
      _error = null;
      _notice = null;
      _progress = null;
    });
    try {
      final data = await work();
      if (mounted && data != null) {
        setState(() {
          _data = data;
          _notice = done;
        });
      }
    } on SessionEnded {
      return;
    } on VideoTooLarge {
      if (mounted) {
        setState(() => _error = 'The video is larger than 300 MB. Choose a smaller video.');
      }
    } on Object catch (error) {
      if (mounted) setState(() => _error = friendly(error));
    } finally {
      if (mounted) {
        setState(() {
          _busySlot = null;
          _progress = null;
        });
      }
    }
  }

  /// Edit the slot: heading, text and, optionally, a new video chosen on this phone.
  Future<void> _edit(Map<String, dynamic> item) {
    final slot = (item['slot'] as num).toInt();
    return _run(slot, () async {
      final draft = await showDialog<_Draft>(
        context: context,
        builder: (_) => _EditDialog(
          slot: slot,
          heading: item['heading'] as String? ?? '',
          body: item['body'] as String? ?? '',
          hasVideo: item['has_video'] == true,
          maxBody: (_data?['max_body_chars'] as num?)?.toInt() ?? 4000,
        ),
      );
      if (draft == null) return null;
      String? uploadId;
      if (draft.chooseVideo) {
        uploadId = await _uploadVideo(slot);
        if (uploadId == null) return null;
      }
      return widget.services.session.call(
        'POST',
        '$_base/$slot',
        body: {'heading': draft.heading, 'body': draft.body, 'upload_id': ?uploadId},
        headers: {'Idempotency-Key': newIdempotencyKey()},
      );
    }, 'Part $slot saved. Members see it the next time their app refreshes.');
  }

  /// Picks and uploads a video; returns its upload ID, or null when cancelled.
  Future<String?> _uploadVideo(int slot) async {
    final maxBytes = (_data?['max_bytes'] as num?)?.toInt() ?? 300 * 1024 * 1024;
    final video = await widget.picker.pick(maxBytes: maxBytes);
    if (video == null) return null;
    try {
      final grant = await widget.services.session.call(
        'POST',
        '$_base/$slot/uploads',
        body: {'content_type': 'video/mp4', 'size_bytes': video.sizeBytes},
        headers: {'Idempotency-Key': newIdempotencyKey()},
      );
      final headers = <String, String>{
        for (final entry in (grant['required_headers'] as Map<String, dynamic>).entries)
          entry.key: '${entry.value}',
      };
      if (mounted) setState(() => _progress = 0);
      final sent = await widget.picker.upload(
        video,
        grant['signed_put_url'] as String,
        headers,
        progress: (value) {
          if (mounted) setState(() => _progress = value);
        },
      );
      if (!sent) {
        throw const ApiFailure(
          0,
          'UPLOAD_FAILED',
          'The video could not be uploaded. Please try again.',
        );
      }
      return grant['upload_id'] as String;
    } finally {
      await widget.picker.discard(video);
    }
  }

  Future<void> _removeVideo(int slot) => _run(slot, () async {
    final yes = await confirmAction(
      context,
      title: 'Remove the video of part $slot?',
      message: 'The text stays. Without text the whole part disappears from the app.',
      confirm: 'Remove video',
      destructive: true,
    );
    if (!yes) return null;
    return widget.services.session.call(
      'POST',
      '$_base/$slot/remove-video',
      headers: {'Idempotency-Key': newIdempotencyKey()},
    );
  }, 'Video removed.');

  Future<void> _remove(int slot, String heading) => _run(slot, () async {
    final yes = await confirmAction(
      context,
      title: 'Remove part $slot?',
      message: '"$heading" will no longer appear in the app. Its video file is deleted.',
      confirm: 'Remove',
      destructive: true,
    );
    if (!yes) return null;
    return widget.services.session.call(
      'POST',
      '$_base/$slot/remove',
      headers: {'Idempotency-Key': newIdempotencyKey()},
    );
  }, 'Part $slot removed.');

  @override
  Widget build(BuildContext context) {
    final data = _data;
    final items = (data?['items'] as List<dynamic>?)?.cast<Map<String, dynamic>>() ?? const [];
    return WorkspacePage(
      title: 'Tutorial',
      subtitle:
          'Up to 3 parts behind the Tutorial button on the customer Home page: a heading, '
          'a text and a video each. Members see changes when their app refreshes.',
      children: [
        if (_notice != null)
          Padding(
            padding: const EdgeInsets.only(bottom: Space.md),
            child: Text(_notice!, style: const TextStyle(color: Palette.success)),
          ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(bottom: Space.md),
            child: Text(_error!, style: const TextStyle(color: Palette.danger)),
          ),
        if (data == null && _error == null) const Skeleton(),
        if (data != null && data['available'] != true)
          const Padding(
            padding: EdgeInsets.only(bottom: Space.md),
            child: Text('Video storage is not set up on the server yet; text still works.'),
          ),
        for (final item in items)
          Padding(
            padding: const EdgeInsets.only(bottom: Space.md),
            child: _SlotCard(
              item: item,
              busy: _busySlot == (item['slot'] as num).toInt(),
              enabled: _busySlot == null,
              progress: _busySlot == (item['slot'] as num).toInt() ? _progress : null,
              onEdit: () => _edit(item),
              onRemoveVideo: () => _removeVideo((item['slot'] as num).toInt()),
              onRemove: () => _remove((item['slot'] as num).toInt(), item['heading'] as String),
            ),
          ),
      ],
    );
  }
}

class _SlotCard extends StatelessWidget {
  const _SlotCard({
    required this.item,
    required this.busy,
    required this.enabled,
    required this.progress,
    required this.onEdit,
    required this.onRemoveVideo,
    required this.onRemove,
  });

  final Map<String, dynamic> item;
  final bool busy;
  final bool enabled;
  final double? progress;
  final VoidCallback onEdit;
  final VoidCallback onRemoveVideo;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context) {
    final heading = item['heading'] as String?;
    final body = item['body'] as String?;
    final hasVideo = item['has_video'] == true;
    final size = (item['size_bytes'] as num?)?.toInt();
    return Panel(
      title: 'Part ${item['slot']}',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(
            heading ?? 'Empty: nothing is shown for this part.',
            style: Theme.of(context).textTheme.titleSmall,
          ),
          if (body != null)
            Padding(
              padding: const EdgeInsets.only(top: Space.xs),
              child: Text(body, maxLines: 4, overflow: TextOverflow.ellipsis),
            ),
          if (heading != null)
            Padding(
              padding: const EdgeInsets.only(top: Space.xs),
              child: Text(
                hasVideo && size != null
                    ? 'Video: ${(size / (1024 * 1024)).toStringAsFixed(1)} MB'
                    : 'No video',
              ),
            ),
          if (busy) ...[
            const SizedBox(height: Space.sm),
            LinearProgressIndicator(value: progress),
            if (progress != null) Text('Uploading ${(progress! * 100).round()} %'),
          ],
          const SizedBox(height: Space.sm),
          Wrap(
            spacing: Space.sm,
            runSpacing: Space.sm,
            children: [
              FilledButton.icon(
                onPressed: enabled ? onEdit : null,
                icon: const Icon(Icons.edit_outlined),
                label: Text(heading == null ? 'Add' : 'Edit'),
              ),
              if (hasVideo)
                OutlinedButton(
                  onPressed: enabled ? onRemoveVideo : null,
                  child: const Text('Remove video'),
                ),
              if (heading != null)
                TextButton(onPressed: enabled ? onRemove : null, child: const Text('Remove')),
            ],
          ),
        ],
      ),
    );
  }
}

class _Draft {
  const _Draft(this.heading, this.body, {required this.chooseVideo});

  final String heading;
  final String body;
  final bool chooseVideo;
}

class _EditDialog extends StatefulWidget {
  const _EditDialog({
    required this.slot,
    required this.heading,
    required this.body,
    required this.hasVideo,
    required this.maxBody,
  });

  final int slot;
  final String heading;
  final String body;
  final bool hasVideo;
  final int maxBody;

  @override
  State<_EditDialog> createState() => _EditDialogState();
}

class _EditDialogState extends State<_EditDialog> {
  late final TextEditingController _heading = TextEditingController(text: widget.heading);
  late final TextEditingController _body = TextEditingController(text: widget.body);
  late bool _chooseVideo = false;
  String? _error;

  @override
  void dispose() {
    _heading.dispose();
    _body.dispose();
    super.dispose();
  }

  void _save() {
    final heading = _heading.text.trim();
    final body = _body.text.trim();
    if (heading.isEmpty) {
      setState(() => _error = 'Write a heading.');
      return;
    }
    if (body.isEmpty && !widget.hasVideo && !_chooseVideo) {
      setState(() => _error = 'Add a text or choose a video.');
      return;
    }
    Navigator.pop(context, _Draft(heading, body, chooseVideo: _chooseVideo));
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: Text('Part ${widget.slot}'),
    content: SingleChildScrollView(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          TextField(
            controller: _heading,
            maxLength: 80,
            decoration: const InputDecoration(
              labelText: 'Heading',
              hintText: 'For example: How to buy',
            ),
          ),
          TextField(
            controller: _body,
            maxLength: widget.maxBody,
            minLines: 3,
            maxLines: 8,
            decoration: const InputDecoration(
              labelText: 'Text (optional)',
              alignLabelWithHint: true,
            ),
          ),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: _chooseVideo,
            onChanged: (value) => setState(() => _chooseVideo = value ?? false),
            title: Text(widget.hasVideo ? 'Replace the video' : 'Add a video (MP4)'),
            subtitle: const Text('You choose it on this phone after Save.'),
          ),
          if (_error != null) Text(_error!, style: const TextStyle(color: Palette.danger)),
        ],
      ),
    ),
    actions: [
      TextButton(onPressed: () => Navigator.pop(context), child: const Text('Back')),
      FilledButton(onPressed: _save, child: const Text('Save')),
    ],
  );
}
