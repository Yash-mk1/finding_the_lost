// Plain data classes for what the Findit API returns.

DateTime? _date(dynamic value) => value == null ? null : DateTime.tryParse(value as String)?.toLocal();

double? _double(dynamic value) => value == null ? null : (value as num).toDouble();

class Author {
  final int id;
  final String username;
  final String displayName;

  Author({required this.id, required this.username, required this.displayName});

  factory Author.fromJson(Map<String, dynamic> json) => Author(
        id: json['id'] as int,
        username: json['username'] as String,
        displayName: (json['display_name'] as String?) ?? json['username'] as String,
      );
}

class AppUser {
  final int id;
  final String username;
  final String email;
  final String displayName;

  AppUser({required this.id, required this.username, required this.email, required this.displayName});

  factory AppUser.fromJson(Map<String, dynamic> json) => AppUser(
        id: json['id'] as int,
        username: json['username'] as String,
        email: (json['email'] as String?) ?? '',
        displayName: ((json['display_name'] as String?) ?? '').isEmpty
            ? json['username'] as String
            : json['display_name'] as String,
      );
}

class PostImage {
  final int id;
  final String url;
  final int width;
  final int height;

  PostImage({required this.id, required this.url, required this.width, required this.height});

  factory PostImage.fromJson(Map<String, dynamic> json) => PostImage(
        id: json['id'] as int,
        url: json['url'] as String,
        width: (json['width'] as int?) ?? 0,
        height: (json['height'] as int?) ?? 0,
      );
}

class Claim {
  final int id;
  final int postId;
  final String postTitle;
  final Author claimant;
  final String answer;
  final String message;
  final String status; // pending | approved | rejected | revoked
  final String finderResponse;
  final DateTime? createdAt;
  final DateTime? decidedAt;

  Claim({
    required this.id,
    required this.postId,
    required this.postTitle,
    required this.claimant,
    required this.answer,
    required this.message,
    required this.status,
    required this.finderResponse,
    this.createdAt,
    this.decidedAt,
  });

  bool get isPending => status == 'pending';
  bool get isApproved => status == 'approved';
  bool get isRevoked => status == 'revoked';

  factory Claim.fromJson(Map<String, dynamic> json) => Claim(
        id: json['id'] as int,
        postId: json['post_id'] as int,
        postTitle: (json['post_title'] as String?) ?? '',
        claimant: Author.fromJson(json['claimant'] as Map<String, dynamic>),
        answer: (json['answer'] as String?) ?? '',
        message: (json['message'] as String?) ?? '',
        status: json['status'] as String,
        finderResponse: (json['finder_response'] as String?) ?? '',
        createdAt: _date(json['created_at']),
        decidedAt: _date(json['decided_at']),
      );
}

class Post {
  final int id;
  final String postType; // found | lost
  final String title;
  final String description;
  final String category;
  final String categoryLabel;
  final String status; // open | claimed | returned | hidden
  final double latitude;
  final double longitude;
  final bool locationIsApproximate;
  final double? approxRadiusM;
  final int? distanceM;
  final String landmark;
  final DateTime? occurredAt;
  final String handover;
  final String handoverLabel;
  final int score;
  final int commentCount;
  final bool hasVoted;
  final String? thumbnail;
  final Author author;
  final int authorReturnedCount;
  final bool isOwner;
  final DateTime? createdAt;
  final DateTime? expiresAt;
  final int pendingClaims;

  // Detail-only fields (empty/null in list responses).
  final List<PostImage> images;
  final String handoverDetails;
  final String verificationQuestion;
  final String guidance;
  final bool claimsEnabled;
  final double? accuracyM;
  final Claim? myClaim;
  final int? pendingClaimCount;

  Post({
    required this.id,
    required this.postType,
    required this.title,
    required this.description,
    required this.category,
    required this.categoryLabel,
    required this.status,
    required this.latitude,
    required this.longitude,
    required this.locationIsApproximate,
    required this.approxRadiusM,
    required this.distanceM,
    required this.landmark,
    required this.occurredAt,
    required this.handover,
    required this.handoverLabel,
    required this.score,
    required this.commentCount,
    required this.hasVoted,
    required this.thumbnail,
    required this.author,
    required this.authorReturnedCount,
    required this.isOwner,
    required this.createdAt,
    required this.expiresAt,
    required this.pendingClaims,
    required this.images,
    required this.handoverDetails,
    required this.verificationQuestion,
    required this.guidance,
    required this.claimsEnabled,
    required this.accuracyM,
    required this.myClaim,
    required this.pendingClaimCount,
  });

  bool get isFound => postType == 'found';
  bool get isOpen => status == 'open';

  factory Post.fromJson(Map<String, dynamic> json) => Post(
        id: json['id'] as int,
        postType: json['post_type'] as String,
        title: json['title'] as String,
        description: (json['description'] as String?) ?? '',
        category: json['category'] as String,
        categoryLabel: (json['category_label'] as String?) ?? json['category'] as String,
        status: json['status'] as String,
        latitude: _double(json['latitude'])!,
        longitude: _double(json['longitude'])!,
        locationIsApproximate: (json['location_is_approximate'] as bool?) ?? false,
        approxRadiusM: _double(json['approx_radius_m']),
        distanceM: json['distance_m'] as int?,
        landmark: (json['landmark'] as String?) ?? '',
        occurredAt: _date(json['occurred_at']),
        handover: (json['handover'] as String?) ?? '',
        handoverLabel: (json['handover_label'] as String?) ?? '',
        score: (json['score'] as int?) ?? 0,
        commentCount: (json['comment_count'] as int?) ?? 0,
        hasVoted: (json['has_voted'] as bool?) ?? false,
        thumbnail: json['thumbnail'] as String?,
        author: Author.fromJson(json['author'] as Map<String, dynamic>),
        authorReturnedCount: (json['author_returned_count'] as int?) ?? 0,
        isOwner: (json['is_owner'] as bool?) ?? false,
        createdAt: _date(json['created_at']),
        expiresAt: _date(json['expires_at']),
        pendingClaims: (json['pending_claims'] as int?) ?? 0,
        images: ((json['images'] as List?) ?? const [])
            .map((e) => PostImage.fromJson(e as Map<String, dynamic>))
            .toList(),
        handoverDetails: (json['handover_details'] as String?) ?? '',
        verificationQuestion: (json['verification_question'] as String?) ?? '',
        guidance: (json['guidance'] as String?) ?? '',
        claimsEnabled: (json['claims_enabled'] as bool?) ?? false,
        accuracyM: _double(json['accuracy_m']),
        myClaim: json['my_claim'] == null ? null : Claim.fromJson(json['my_claim'] as Map<String, dynamic>),
        pendingClaimCount: json['pending_claim_count'] as int?,
      );
}

class Comment {
  final int id;
  final int? parent;
  final Author author;
  final bool isPostAuthor;
  final String body;
  final DateTime? createdAt;

  Comment({
    required this.id,
    required this.parent,
    required this.author,
    required this.isPostAuthor,
    required this.body,
    required this.createdAt,
  });

  factory Comment.fromJson(Map<String, dynamic> json) => Comment(
        id: json['id'] as int,
        parent: json['parent'] as int?,
        author: Author.fromJson(json['author'] as Map<String, dynamic>),
        isPostAuthor: (json['is_post_author'] as bool?) ?? false,
        body: json['body'] as String,
        createdAt: _date(json['created_at']),
      );
}

class Choice {
  final String value;
  final String label;
  final String guidance;

  const Choice(this.value, this.label, [this.guidance = '']);

  factory Choice.fromJson(Map<String, dynamic> json) =>
      Choice(json['value'] as String, json['label'] as String, (json['guidance'] as String?) ?? '');
}

class AppMeta {
  final List<Choice> categories;
  final List<Choice> handoverOptions;
  final List<Choice> reportReasons;
  final int approxRadiusM;
  final int maxImages;
  final int postLifetimeDays;

  AppMeta({
    required this.categories,
    required this.handoverOptions,
    required this.reportReasons,
    required this.approxRadiusM,
    required this.maxImages,
    required this.postLifetimeDays,
  });

  factory AppMeta.fromJson(Map<String, dynamic> json) {
    List<Choice> list(String key) =>
        ((json[key] as List?) ?? const []).map((e) => Choice.fromJson(e as Map<String, dynamic>)).toList();
    return AppMeta(
      categories: list('categories'),
      handoverOptions: list('handover_options'),
      reportReasons: list('report_reasons'),
      approxRadiusM: (json['approx_radius_m'] as int?) ?? 250,
      maxImages: (json['max_images'] as int?) ?? 5,
      postLifetimeDays: (json['post_lifetime_days'] as int?) ?? 30,
    );
  }

  String categoryLabel(String value) =>
      categories.firstWhere((c) => c.value == value, orElse: () => Choice(value, value)).label;

  Choice? handover(String value) {
    for (final option in handoverOptions) {
      if (option.value == value) return option;
    }
    return null;
  }
}

class PagedResult<T> {
  final List<T> results;
  final bool hasMore;
  final int count;

  PagedResult(this.results, this.hasMore, this.count);
}

/// A private chat about one post, between its author and one other person.
class Conversation {
  final int id;
  final int postId;
  final String postTitle;
  final String postType; // found | lost
  final String postStatus;
  final String category;
  final String? thumbnail;
  final Author otherUser;
  final bool iAmAuthor;
  final String lastMessage;
  final bool lastFromMe;
  final DateTime? lastMessageAt;
  final int unread;
  final bool blocked;
  final bool blockedByMe;

  Conversation({
    required this.id,
    required this.postId,
    required this.postTitle,
    required this.postType,
    required this.postStatus,
    required this.category,
    required this.thumbnail,
    required this.otherUser,
    required this.iAmAuthor,
    required this.lastMessage,
    required this.lastFromMe,
    required this.lastMessageAt,
    required this.unread,
    required this.blocked,
    required this.blockedByMe,
  });

  factory Conversation.fromJson(Map<String, dynamic> json) {
    final post = json['post'] as Map<String, dynamic>;
    final last = json['last_message'] as Map<String, dynamic>?;
    return Conversation(
      id: json['id'] as int,
      postId: post['id'] as int,
      postTitle: (post['title'] as String?) ?? '',
      postType: (post['post_type'] as String?) ?? 'found',
      postStatus: (post['status'] as String?) ?? 'open',
      category: (post['category'] as String?) ?? 'other',
      thumbnail: post['thumbnail'] as String?,
      otherUser: Author.fromJson(json['other_user'] as Map<String, dynamic>),
      iAmAuthor: (json['i_am_author'] as bool?) ?? false,
      lastMessage: (last?['body'] as String?) ?? '',
      lastFromMe: (last?['sender_is_me'] as bool?) ?? false,
      lastMessageAt: _date(json['last_message_at']),
      unread: (json['unread'] as int?) ?? 0,
      blocked: (json['blocked'] as bool?) ?? false,
      blockedByMe: (json['blocked_by_me'] as bool?) ?? false,
    );
  }
}

class ChatMessage {
  final int id;
  final String body;
  final bool fromMe;
  final bool isRead;
  final DateTime? createdAt;

  ChatMessage({required this.id, required this.body, required this.fromMe, required this.isRead, this.createdAt});

  factory ChatMessage.fromJson(Map<String, dynamic> json) => ChatMessage(
        id: json['id'] as int,
        body: (json['body'] as String?) ?? '',
        fromMe: (json['sender_is_me'] as bool?) ?? false,
        isRead: (json['is_read'] as bool?) ?? false,
        createdAt: _date(json['created_at']),
      );
}

/// One poll of a chat: new messages plus its blocked state.
class ChatUpdate {
  final List<ChatMessage> messages;
  final bool blocked;
  final bool blockedByMe;
  final String safetyNote;

  ChatUpdate(this.messages, this.blocked, this.blockedByMe, this.safetyNote);
}

/// "This post looks like one of yours": a lost/found match the server found.
class MatchNotification {
  final int id;
  final String title;

  /// The other person's post.
  final Post post;

  /// Your own post it looks like.
  final int aboutPostId;
  final String aboutPostTitle;
  final String aboutPostType;
  final double score;
  final int? distanceM;
  final List<String> reasons;
  bool read;
  final DateTime? createdAt;

  MatchNotification({
    required this.id,
    required this.title,
    required this.post,
    required this.aboutPostId,
    required this.aboutPostTitle,
    required this.aboutPostType,
    required this.score,
    required this.distanceM,
    required this.reasons,
    required this.read,
    required this.createdAt,
  });

  factory MatchNotification.fromJson(Map<String, dynamic> json) => MatchNotification(
        id: json['id'] as int,
        title: (json['title'] as String?) ?? 'A post looks like yours',
        post: Post.fromJson(json['post'] as Map<String, dynamic>),
        aboutPostId: (json['about_post_id'] as int?) ?? 0,
        aboutPostTitle: (json['about_post_title'] as String?) ?? '',
        aboutPostType: (json['about_post_type'] as String?) ?? 'lost',
        score: (json['score'] as num?)?.toDouble() ?? 0,
        distanceM: (json['distance_m'] as num?)?.toInt(),
        reasons: ((json['reasons'] as List?) ?? const []).map((e) => e.toString()).toList(),
        read: (json['read'] as bool?) ?? false,
        createdAt: _date(json['created_at']),
      );
}

/// One entry in a post's "Possible matches" list.
class PostMatch {
  final Post post;
  final double score;
  final int? distanceM;
  final List<String> reasons;

  PostMatch({required this.post, required this.score, required this.distanceM, required this.reasons});

  factory PostMatch.fromJson(Map<String, dynamic> json) => PostMatch(
        post: Post.fromJson(json['post'] as Map<String, dynamic>),
        score: (json['score'] as num?)?.toDouble() ?? 0,
        distanceM: (json['distance_m'] as num?)?.toInt(),
        reasons: ((json['reasons'] as List?) ?? const []).map((e) => e.toString()).toList(),
      );
}

/// A search-by-photo result: the post and how alike its photo looks (0..1).
class PhotoMatch {
  final Post post;
  final double similarity;

  PhotoMatch(this.post, this.similarity);

  factory PhotoMatch.fromJson(Map<String, dynamic> json) =>
      PhotoMatch(Post.fromJson(json), (json['similarity'] as num?)?.toDouble() ?? 0);
}

/// The numbers on the Messages tab and the notifications bell.
class UnreadCounts {
  final int messages;
  final int notifications;
  const UnreadCounts(this.messages, this.notifications);
}
