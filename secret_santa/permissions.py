ACCESS = "secret_santa.basic_access"
MANAGE = "secret_santa.manage_sessions"


def can_access(user):
    return user.has_perm(ACCESS) or user.has_perm(MANAGE)
