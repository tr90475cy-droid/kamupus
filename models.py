from datetime import datetime
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


class User(db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    nickname = db.Column(db.String(60), nullable=True)
    school = db.Column(db.String(150), nullable=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    phone = db.Column(db.String(20))
    whatsapp_number = db.Column(db.String(20))
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), default='student', nullable=False)
    verification_status = db.Column(db.String(20), default='unverified', nullable=False)
    bio = db.Column(db.String(200))
    avatar_seed = db.Column(db.String(40))
    profile_picture_path = db.Column(db.String(255))
    subaccount_code = db.Column(db.String(50), index=True)
    paystack_recipient_code = db.Column(db.String(50))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    last_seen = db.Column(db.DateTime, nullable=True)

    email_verified = db.Column(db.Boolean, nullable=True)       # None = grandfathered (pre-OTP account)
    last_digest_sent_at = db.Column(db.DateTime, nullable=True)  # when we last emailed the weekly digest

    verification = db.relationship(
        'StudentVerification',
        back_populates='user',
        uselist=False,
        foreign_keys='StudentVerification.user_id',
        cascade='all, delete-orphan',
    )
    posts = db.relationship('Post', backref='author', cascade='all, delete-orphan')
    email_otps = db.relationship(
        'EmailOTP',
        back_populates='user',
        cascade='all, delete-orphan',
        order_by='EmailOTP.created_at.desc()',
    )


class StudentVerification(db.Model):
    __tablename__ = 'student_verifications'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), unique=True, nullable=False)
    matric_no = db.Column(db.String(50), nullable=False, unique=True)
    school = db.Column(db.String(150), nullable=True)
    faculty = db.Column(db.String(120), nullable=False)
    department = db.Column(db.String(120), nullable=False)
    level = db.Column(db.String(10), nullable=False)
    admission_year = db.Column(db.String(10), nullable=False)
    admission_letter_path = db.Column(db.String(255))
    status = db.Column(db.String(20), default='pending', nullable=False)
    rejection_reason = db.Column(db.Text)
    ai_score = db.Column(db.Float)
    ai_flags = db.Column(db.Text)
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    reviewed_at = db.Column(db.DateTime)
    reviewed_by = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'))

    ai_screening = db.Column(db.Text, nullable=True)  # JSON from L1 screening bot (never auto-approves)

    user = db.relationship('User', back_populates='verification', foreign_keys=[user_id])
    reviewer = db.relationship('User', foreign_keys=[reviewed_by])

    __table_args__ = (
        db.Index('ix_sv_status_submitted', 'status', 'submitted_at'),
    )


class Post(db.Model):
    __tablename__ = 'posts'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    content = db.Column(db.Text, nullable=False)
    image_path = db.Column(db.String(255))
    anonymous = db.Column(db.Boolean, default=False, nullable=False)
    tag = db.Column(db.String(30), default='gist', nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    views = db.Column(db.Integer, default=0, nullable=False)
    reposts_count = db.Column(db.Integer, default=0, nullable=False)

    likes = db.relationship('Like', backref='post', cascade='all, delete-orphan')
    comments = db.relationship(
        'Comment',
        backref='post',
        cascade='all, delete-orphan',
        order_by='Comment.created_at',
    )
    reposts = db.relationship('PostRepost', backref='post', cascade='all, delete-orphan')


class Like(db.Model):
    __tablename__ = 'likes'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey('posts.id', ondelete='CASCADE'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint('user_id', 'post_id', name='uq_user_post_like'),)


class Comment(db.Model):
    __tablename__ = 'comments'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey('posts.id', ondelete='CASCADE'), nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey('comments.id', ondelete='CASCADE'), nullable=True)
    content = db.Column(db.Text, nullable=False)
    anonymous = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    user = db.relationship('User', foreign_keys=[user_id])
    replies = db.relationship(
        'Comment',
        backref=db.backref('parent', remote_side=[id]),
        cascade='all, delete-orphan',
    )


class PostRepost(db.Model):
    __tablename__ = 'post_reposts'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey('posts.id', ondelete='CASCADE'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint('user_id', 'post_id', name='uq_post_repost'),)


class ChatRoom(db.Model):
    __tablename__ = 'chat_rooms'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    is_group = db.Column(db.Boolean, default=True, nullable=False)
    dm_key = db.Column(db.String(50), unique=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    messages = db.relationship(
        'ChatMessage',
        backref='room',
        cascade='all, delete-orphan',
        order_by='ChatMessage.created_at',
    )
    members = db.relationship('ChatMember', backref='room', cascade='all, delete-orphan')


class ChatMember(db.Model):
    __tablename__ = 'chat_members'
    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.Integer, db.ForeignKey('chat_rooms.id', ondelete='CASCADE'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    joined_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint('room_id', 'user_id', name='uq_room_user'),)

    user = db.relationship('User')


class ChatMessage(db.Model):
    __tablename__ = 'chat_messages'
    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.Integer, db.ForeignKey('chat_rooms.id', ondelete='CASCADE'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)
    read_at = db.Column(db.DateTime, nullable=True, index=True)

    user = db.relationship('User')


class Listing(db.Model):
    __tablename__ = 'listings'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text)
    price = db.Column(db.Float, nullable=False)
    category = db.Column(db.String(40), default='other', nullable=False)
    image_path = db.Column(db.String(255))
    sold = db.Column(db.Boolean, default=False, nullable=False, index=True)

    featured = db.Column(db.Boolean, default=False, nullable=False, index=True)
    featured_until = db.Column(db.DateTime, index=True)
    featured_days = db.Column(db.Integer, default=0, nullable=False)
    featured_amount_paid = db.Column(db.Float, default=0, nullable=False)
    featured_last_payment_ref = db.Column(db.String(100))

    sold_at = db.Column(db.DateTime)
    buyer_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'))
    payment_reference = db.Column(db.String(100), index=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    seller = db.relationship('User', foreign_keys=[user_id])
    buyer = db.relationship('User', foreign_keys=[buyer_id])


class AdPayment(db.Model):
    __tablename__ = 'ad_payments'
    id = db.Column(db.Integer, primary_key=True)
    listing_id = db.Column(db.Integer, db.ForeignKey('listings.id', ondelete='CASCADE'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    days = db.Column(db.Integer, nullable=False)
    amount = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(20), default='pending', nullable=False, index=True)
    reference = db.Column(db.String(50), unique=True, nullable=False)
    payer_note = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    approved_at = db.Column(db.DateTime)
    approved_by = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'))

    listing = db.relationship('Listing', backref='ad_payments')
    user = db.relationship('User', foreign_keys=[user_id])


class Assignment(db.Model):
    __tablename__ = 'assignments'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    course_code = db.Column(db.String(20), nullable=False)
    course_title = db.Column(db.String(120))
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    due_date = db.Column(db.DateTime, nullable=False, index=True)
    completed = db.Column(db.Boolean, default=False, nullable=False)
    attachment_path = db.Column(db.String(255))
    attachment_name = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    user = db.relationship('User')


class Event(db.Model):
    __tablename__ = 'events'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    venue = db.Column(db.String(200))
    starts_at = db.Column(db.DateTime, nullable=False, index=True)
    image_path = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    host = db.relationship('User')
    rsvps = db.relationship('EventRSVP', backref='event', cascade='all, delete-orphan')


class EventRSVP(db.Model):
    __tablename__ = 'event_rsvps'
    id = db.Column(db.Integer, primary_key=True)
    event_id = db.Column(db.Integer, db.ForeignKey('events.id', ondelete='CASCADE'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint('event_id', 'user_id', name='uq_event_user'),)


class Connection(db.Model):
    __tablename__ = 'connections'
    id = db.Column(db.Integer, primary_key=True)
    requester_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    recipient_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    status = db.Column(db.String(20), default='pending', nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    requester = db.relationship('User', foreign_keys=[requester_id])
    recipient = db.relationship('User', foreign_keys=[recipient_id])

    __table_args__ = (db.UniqueConstraint('requester_id', 'recipient_id', name='uq_connection_pair'),)


class Follow(db.Model):
    __tablename__ = 'follows'
    id = db.Column(db.Integer, primary_key=True)
    follower_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    following_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint('follower_id', 'following_id', name='uq_follow_pair'),)

    follower = db.relationship('User', foreign_keys=[follower_id])
    following = db.relationship('User', foreign_keys=[following_id])


class ProfileView(db.Model):
    __tablename__ = 'profile_views'
    id = db.Column(db.Integer, primary_key=True)
    viewer_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    viewed_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class AdminAction(db.Model):
    __tablename__ = 'admin_actions'
    id = db.Column(db.Integer, primary_key=True)
    admin_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    action = db.Column(db.String(50), nullable=False)
    target_user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'))
    target_detail = db.Column(db.String(255))
    ip_address = db.Column(db.String(45))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    admin = db.relationship('User', foreign_keys=[admin_id])


class PastQuestion(db.Model):
    __tablename__ = 'past_questions'
    id = db.Column(db.Integer, primary_key=True)
    course_code = db.Column(db.String(20), nullable=False, index=True)
    course_title = db.Column(db.String(120))
    department = db.Column(db.String(80), index=True)
    level = db.Column(db.String(10), index=True)
    semester = db.Column(db.String(10))
    year = db.Column(db.Integer, index=True)
    file_path = db.Column(db.String(500), nullable=False)
    file_name = db.Column(db.String(200))
    file_size = db.Column(db.Integer)
    uploader_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'))
    approved = db.Column(db.Boolean, default=False, nullable=False, index=True)
    reject_reason = db.Column(db.String(200))
    downloads = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    uploader = db.relationship('User')

    __table_args__ = (
        db.Index('ix_pq_course_level_year', 'course_code', 'level', 'year'),
    )


class VideoPost(db.Model):
    __tablename__ = 'video_posts'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    video_url = db.Column(db.String(500), nullable=False)
    thumbnail_url = db.Column(db.String(500))
    caption = db.Column(db.Text)
    hashtags = db.Column(db.String(500))
    music = db.Column(db.String(200))
    duration = db.Column(db.Float)
    views = db.Column(db.Integer, default=0, nullable=False)
    likes_count = db.Column(db.Integer, default=0, nullable=False)
    comments_count = db.Column(db.Integer, default=0, nullable=False)
    saves_count = db.Column(db.Integer, default=0, nullable=False)
    reposts_count = db.Column(db.Integer, default=0, nullable=False)
    is_draft = db.Column(db.Boolean, default=False, nullable=False)
    is_hidden = db.Column(db.Boolean, default=False, nullable=False, index=True)
    moderation_status = db.Column(db.String(20), default='approved', nullable=False, index=True)
    moderation_score = db.Column(db.Float)
    report_count = db.Column(db.Integer, default=0, nullable=False)
    cloudinary_id = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    author = db.relationship('User', backref='video_posts')
    likes = db.relationship('VideoLike', backref='video', cascade='all, delete-orphan')
    comments = db.relationship('VideoComment', backref='video', cascade='all, delete-orphan')
    saves = db.relationship('VideoSave', backref='video', cascade='all, delete-orphan')
    reports = db.relationship('VideoReport', backref='video', cascade='all, delete-orphan')
    reposts = db.relationship('VideoRepost', backref='video', cascade='all, delete-orphan')
    tags = db.relationship('VideoTag', backref='video', cascade='all, delete-orphan')


class VideoLike(db.Model):
    __tablename__ = 'video_likes'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    video_id = db.Column(db.Integer, db.ForeignKey('video_posts.id', ondelete='CASCADE'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint('user_id', 'video_id', name='uq_video_like'),)


class VideoComment(db.Model):
    __tablename__ = 'video_comments'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    video_id = db.Column(db.Integer, db.ForeignKey('video_posts.id', ondelete='CASCADE'), nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey('video_comments.id', ondelete='CASCADE'), nullable=True)
    content = db.Column(db.Text, nullable=False)
    anonymous = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    user = db.relationship('User')
    replies = db.relationship(
        'VideoComment',
        backref=db.backref('parent', remote_side=[id]),
        cascade='all, delete-orphan',
    )


class VideoSave(db.Model):
    __tablename__ = 'video_saves'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    video_id = db.Column(db.Integer, db.ForeignKey('video_posts.id', ondelete='CASCADE'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint('user_id', 'video_id', name='uq_video_save'),)


class VideoReport(db.Model):
    __tablename__ = 'video_reports'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    video_id = db.Column(db.Integer, db.ForeignKey('video_posts.id', ondelete='CASCADE'), nullable=False)
    reason = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint('user_id', 'video_id', name='uq_video_report'),)


class VideoRepost(db.Model):
    __tablename__ = 'video_reposts'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    video_id = db.Column(db.Integer, db.ForeignKey('video_posts.id', ondelete='CASCADE'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint('user_id', 'video_id', name='uq_video_repost'),)


class VideoTag(db.Model):
    __tablename__ = 'video_tags'
    id = db.Column(db.Integer, primary_key=True)
    video_id = db.Column(db.Integer, db.ForeignKey('video_posts.id', ondelete='CASCADE'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (db.UniqueConstraint('video_id', 'user_id', name='uq_video_tag'),)

    user = db.relationship('User')


class Notification(db.Model):
    __tablename__ = 'notifications'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    type = db.Column(db.String(30), nullable=False)
    target_type = db.Column(db.String(20))
    target_id = db.Column(db.Integer)
    preview = db.Column(db.String(200))
    read_at = db.Column(db.DateTime, nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    actor = db.relationship('User', foreign_keys=[actor_id])


class PasswordResetToken(db.Model):
    __tablename__ = 'password_reset_token'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    token_hash = db.Column(db.String(255), nullable=False, index=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    used_at = db.Column(db.DateTime)
    requested_ip = db.Column(db.String(45))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)


class UserBlock(db.Model):
    __tablename__ = 'user_blocks'
    id = db.Column(db.Integer, primary_key=True)
    blocker_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    blocked_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        db.UniqueConstraint('blocker_id', 'blocked_id', name='uq_user_block_pair'),
    )


class UserReport(db.Model):
    __tablename__ = 'user_reports'
    id = db.Column(db.Integer, primary_key=True)
    reporter_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    reported_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    reason = db.Column(db.String(200), nullable=False)
    context = db.Column(db.String(500))
    room_id = db.Column(db.Integer)
    status = db.Column(db.String(20), default='pending', nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class EmailOTP(db.Model):
    __tablename__ = 'email_otp'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    code_hash = db.Column(db.String(64), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    used_at = db.Column(db.DateTime)
    requested_ip = db.Column(db.String(64))
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    user = db.relationship('User', back_populates='email_otps')