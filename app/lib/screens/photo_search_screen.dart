import 'dart:io';

import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';
import 'package:provider/provider.dart';

import '../api.dart';
import '../models.dart';
import '../session.dart';
import '../widgets.dart';
import 'post_detail_screen.dart';

/// Asks for a photo (camera or gallery) and opens the search-by-photo
/// results. Does nothing if the person cancels.
Future<void> startPhotoSearch(BuildContext context, {double? lat, double? lng}) async {
  final source = await showModalBottomSheet<ImageSource>(
    context: context,
    showDragHandle: true,
    builder: (context) => SafeArea(
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        const Padding(
          padding: EdgeInsets.fromLTRB(20, 0, 20, 8),
          child: Text('Search with a photo of the item. We show posts whose photos look alike, nearest area first.'),
        ),
        ListTile(
          leading: const Icon(Icons.photo_camera_outlined),
          title: const Text('Take a photo'),
          onTap: () => Navigator.pop(context, ImageSource.camera),
        ),
        ListTile(
          leading: const Icon(Icons.photo_library_outlined),
          title: const Text('Choose from gallery'),
          subtitle: const Text('e.g. an old photo of your lost item'),
          onTap: () => Navigator.pop(context, ImageSource.gallery),
        ),
        const SizedBox(height: 8),
      ]),
    ),
  );
  if (source == null || !context.mounted) return;
  XFile? picked;
  try {
    picked = await ImagePicker().pickImage(source: source, maxWidth: 1600, maxHeight: 1600, imageQuality: 85);
  } catch (_) {
    if (context.mounted) showSnack(context, "Couldn't open the camera or gallery.", error: true);
    return;
  }
  if (picked == null || !context.mounted) return;
  final photo = File(picked.path);
  await Navigator.of(context).push(MaterialPageRoute(
    builder: (_) => PhotoSearchScreen(photo: photo, lat: lat, lng: lng),
  ));
}

class PhotoSearchScreen extends StatefulWidget {
  final File photo;
  final double? lat, lng;

  const PhotoSearchScreen({super.key, required this.photo, this.lat, this.lng});

  @override
  State<PhotoSearchScreen> createState() => _PhotoSearchScreenState();
}

class _PhotoSearchScreenState extends State<PhotoSearchScreen> {
  List<PhotoMatch>? _results;
  bool _closest = false;
  String? _error;
  String? _type; // null = found and lost
  bool _nearOnly = true;

  @override
  void initState() {
    super.initState();
    _search();
  }

  bool get _hasLocation => widget.lat != null && widget.lng != null;

  Future<void> _search() async {
    setState(() {
      _results = null;
      _error = null;
    });
    try {
      final found = await context.read<Session>().api.searchByPhoto(
            widget.photo,
            lat: _nearOnly ? widget.lat : null,
            lng: _nearOnly ? widget.lng : null,
            radiusKm: 10,
            type: _type,
          );
      if (mounted) {
        setState(() {
          _results = found.results;
          _closest = found.closest;
        });
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      appBar: AppBar(title: const Text('Search by photo')),
      body: Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 4),
          child: Row(children: [
            ClipRRect(
              borderRadius: BorderRadius.circular(8),
              child: Image.file(widget.photo, width: 64, height: 64, fit: BoxFit.cover, cacheWidth: 200),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Text(
                'Matches by colour and look, so check each result. The photo is not saved.',
                style: theme.textTheme.bodySmall,
              ),
            ),
          ]),
        ),
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12),
          child: Wrap(spacing: 8, children: [
            for (final (value, label) in const <(String?, String)>[(null, 'All'), ('found', 'Found'), ('lost', 'Lost')])
              ChoiceChip(
                label: Text(label),
                selected: _type == value,
                onSelected: (_) {
                  setState(() => _type = value);
                  _search();
                },
              ),
            if (_hasLocation)
              FilterChip(
                label: const Text('Within 10 km'),
                selected: _nearOnly,
                onSelected: (selected) {
                  setState(() => _nearOnly = selected);
                  _search();
                },
              ),
          ]),
        ),
        const Divider(height: 12),
        Expanded(child: _body(theme)),
      ]),
    );
  }

  Widget _body(ThemeData theme) {
    if (_error != null) {
      return MessageView(icon: Icons.error_outline, title: "Couldn't search", body: _error, actionLabel: 'Try again', onAction: _search);
    }
    final results = _results;
    if (results == null) return const Center(child: CircularProgressIndicator());
    if (results.isEmpty) {
      return MessageView(
        icon: Icons.image_search,
        title: 'No look-alike photos',
        body: _nearOnly && _hasLocation
            ? 'Nothing nearby looks like this photo. Try turning off "Within 10 km", or search by words.'
            : 'Nothing looks like this photo yet. Try searching by words, or post it so others can find it.',
      );
    }
    final note = _closest ? 1 : 0;
    return ListView.builder(
      padding: const EdgeInsets.only(bottom: 24),
      itemCount: results.length + note,
      itemBuilder: (context, index) {
        if (index < note) {
          return Padding(
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 8),
            child: Text(
              'No clear match. These are the closest photos; check them carefully.',
              style: theme.textTheme.bodySmall,
            ),
          );
        }
        final match = results[index - note];
        return PostCard(
          post: match.post,
          trailing: Text('${(match.similarity * 100).round()}% alike',
              style: theme.textTheme.labelSmall?.copyWith(color: theme.colorScheme.primary)),
          onTap: () => Navigator.of(context)
              .push(MaterialPageRoute(builder: (_) => PostDetailScreen(postId: match.post.id))),
        );
      },
    );
  }
}
