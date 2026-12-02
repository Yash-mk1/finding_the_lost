import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../api.dart';
import '../models.dart';
import '../session.dart';
import '../widgets.dart';
import 'post_detail_screen.dart';

/// Possible matches: "A black wallet was found 300 m from where you lost
/// yours." The server only suggests posts pinned near yours, of the same kind
/// of item, with words or photos in common.
class NotificationsScreen extends StatefulWidget {
  const NotificationsScreen({super.key});

  @override
  State<NotificationsScreen> createState() => _NotificationsScreenState();
}

class _NotificationsScreenState extends State<NotificationsScreen> {
  final List<MatchNotification> _items = [];
  int _page = 1;
  bool _hasMore = true;
  bool _loading = false;
  String? _error;

  ApiClient get _api => context.read<Session>().api;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    setState(() {
      _items.clear();
      _page = 1;
      _hasMore = true;
      _error = null;
    });
    await _loadMore();
  }

  Future<void> _loadMore() async {
    if (_loading || !_hasMore) return;
    setState(() => _loading = true);
    try {
      final page = await _api.notifications(page: _page);
      if (!mounted) return;
      setState(() {
        _items.addAll(page.results);
        _hasMore = page.hasMore;
        _page += 1;
      });
    } on ApiException catch (e) {
      if (mounted) {
        setState(() {
          _error = e.message;
          _hasMore = false;
        });
      }
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _open(MatchNotification item) async {
    if (!item.read) {
      setState(() => item.read = true);
      try {
        await _api.markNotificationsRead([item.id]);
      } on ApiException {
        // Only the badge is affected; it corrects itself next time.
      }
    }
    if (!mounted) return;
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => PostDetailScreen(postId: item.post.id)));
  }

  Future<void> _markAllRead() async {
    try {
      await _api.markNotificationsRead();
      if (!mounted) return;
      setState(() {
        for (final item in _items) {
          item.read = true;
        }
      });
    } on ApiException catch (e) {
      if (mounted) showSnack(context, e.message, error: true);
    }
  }

  @override
  Widget build(BuildContext context) {
    final anyUnread = _items.any((item) => !item.read);
    return Scaffold(
      appBar: AppBar(
        title: const Text('Possible matches'),
        actions: [
          if (anyUnread) TextButton(onPressed: _markAllRead, child: const Text('Mark all read')),
        ],
      ),
      body: RefreshIndicator(onRefresh: _refresh, child: _body()),
    );
  }

  Widget _body() {
    if (_error != null && _items.isEmpty) {
      return ListView(children: [
        const SizedBox(height: 80),
        MessageView(
          icon: Icons.cloud_off_outlined,
          title: "Couldn't load notifications",
          body: _error,
          actionLabel: 'Try again',
          onAction: _refresh,
        ),
      ]);
    }
    if (_items.isEmpty) {
      if (_loading) return const Center(child: CircularProgressIndicator());
      return ListView(children: const [
        SizedBox(height: 80),
        MessageView(
          icon: Icons.notifications_none,
          title: 'No matches yet',
          body: "When someone posts an item near where you lost yours that looks like it, it shows up here "
              "and we email you. You don't have to keep checking the feed.",
        ),
      ]);
    }
    return NotificationListener<ScrollNotification>(
      onNotification: (n) {
        if (n.metrics.pixels > n.metrics.maxScrollExtent - 300) _loadMore();
        return false;
      },
      child: ListView.builder(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.symmetric(vertical: 8),
        itemCount: _items.length + 1,
        itemBuilder: (context, index) {
          if (index == _items.length) {
            return Padding(
              padding: const EdgeInsets.all(20),
              child: Center(child: _loading ? const CircularProgressIndicator() : const SizedBox.shrink()),
            );
          }
          return _MatchTile(item: _items[index], onTap: () => _open(_items[index]));
        },
      ),
    );
  }
}

class _MatchTile extends StatelessWidget {
  final MatchNotification item;
  final VoidCallback onTap;

  const _MatchTile({required this.item, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final unread = !item.read;
    return Card(
      margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
      color: unread ? theme.colorScheme.primaryContainer.withValues(alpha: 0.35) : null,
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.all(10),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            ClipRRect(
              borderRadius: BorderRadius.circular(8),
              child: SizedBox(
                width: 72,
                height: 72,
                child: NetImage(item.post.thumbnail, cacheWidth: 240, placeholderIcon: categoryIcon(item.post.category)),
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  TypeBadge(item.post.postType),
                  const SizedBox(width: 6),
                  if (item.post.status != 'open') StatusBadge(item.post.status),
                  const Spacer(),
                  if (unread)
                    Container(
                      width: 10,
                      height: 10,
                      decoration: BoxDecoration(color: theme.colorScheme.primary, shape: BoxShape.circle),
                    ),
                ]),
                const SizedBox(height: 6),
                Text(item.title,
                    style: theme.textTheme.titleSmall?.copyWith(fontWeight: unread ? FontWeight.w700 : FontWeight.w500)),
                const SizedBox(height: 4),
                Text('Your post: ${item.aboutPostTitle}',
                    maxLines: 1, overflow: TextOverflow.ellipsis, style: theme.textTheme.bodySmall),
                const SizedBox(height: 4),
                for (final reason in item.reasons.take(4))
                  Padding(
                    padding: const EdgeInsets.only(top: 2),
                    child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Icon(Icons.check, size: 14, color: theme.colorScheme.outline),
                      const SizedBox(width: 4),
                      Expanded(child: Text(reason, style: theme.textTheme.bodySmall)),
                    ]),
                  ),
                const SizedBox(height: 4),
                Text(timeAgo(item.createdAt),
                    style: theme.textTheme.labelSmall?.copyWith(color: theme.colorScheme.outline)),
              ]),
            ),
          ]),
        ),
      ),
    );
  }
}
