# STL
import os
from typing import NotRequired, TypedDict, cast, override
from datetime import UTC, datetime
from collections.abc import Generator
from urllib.parse import urlparse
from uuid import UUID, uuid5

# LOCAL
from sonamute.log import LOG
from sonamute.utils import fake_uuid, int_to_uuid
from sonamute.file_io import try_load_json_file
from sonamute.smtypes import Author, Platform, Community, PreMessage, KnownPlatforms
from sonamute.sources.generic import NULL_INT_ID, FileFetcher

OG = TypedDict(
    "OG",
    {
        "title": str,
        "description": str,
        "image": str,
    },
)

LiveJournalComment = TypedDict(
    "LiveJournalComment",
    {
        "id": int,
        "talk_id": int,
        "parent_id": int,
        "level": int,
        "author": str,
        "username": str,
        "date": str,
        "date_unix": int,
        "body": str,
        "userpic": NotRequired[str],
        "subject": NotRequired[str],
        "deleted": NotRequired[bool],
    },
)

LiveJournalPost = TypedDict(
    "LiveJournalPost",
    {
        "id": int,
        "url": str,
        "title": str,
        "date": str,
        "date_unix": int,
        "author": str,
        "body": str,
        "reply_count": NotRequired[int],
        "og": OG,
        "comments": NotRequired[list[LiveJournalComment]],
        "tags": NotRequired[list[str]],
    },
)


def get_journal_name(url: str) -> str:
    parsed = urlparse(url)
    hostname = parsed.hostname
    parts = hostname.split(".") if hostname else [""]
    return parts[0]


def format_post_content(post: LiveJournalPost) -> str:
    title = post["title"]
    body = post["body"]

    return f"{title}\n\n{body}"


def format_comment_content(comment: LiveJournalComment) -> str:
    content = ""
    if subject := comment.get("subject"):
        content += subject + "\n\n"
    content += comment["body"]
    return content


def construct_comment_id(platform_id: int, post_id: int, comment_id: int) -> UUID:
    return uuid5(int_to_uuid(platform_id), f"comment:{post_id}:{comment_id}")


class LiveJournalFetcher(FileFetcher):
    platform: Platform = {
        "id": KnownPlatforms.LiveJournal.value,
        "name": KnownPlatforms.LiveJournal.name,
    }

    @override
    def get_files(self) -> Generator[LiveJournalPost, None, None]:
        for root, _, files in os.walk(self.root):
            for filename in files:
                if not filename.endswith(".json"):
                    LOG.debug(
                        f"Skip LiveJournal file {root}/{filename}; wrong extension"
                    )
                    continue

                data = cast(
                    LiveJournalPost, try_load_json_file(os.path.join(root, filename))
                )
                if not data:
                    LOG.debug(f"Skip LiveJournal file {root}/{filename}; missing data")
                    continue

                if not data.get("id"):
                    LOG.debug(f"Skip LiveJournal file {root}/{filename}; no id")

                if not data.get("date_unix"):
                    LOG.debug(f"Skip LiveJournal file {root}/{filename}; no date_unix")
                    continue

                LOG.info(f"Opening LiveJournal file {root}/{filename}")
                yield data

    @override
    def get_community(self, raw_src: LiveJournalPost) -> Community:
        community_name = get_journal_name(raw_src["url"])

        return Community(
            {
                "id": fake_uuid(community_name),
                "name": community_name,
                "platform": self.platform,
            }
        )

    @override
    def get_author(self, raw_msg: LiveJournalPost | LiveJournalComment) -> Author:
        # NOTE: comments also have "username"; doesn't seem important
        # only different from author in 32 known but irrelevant cases
        author_name = raw_msg["author"]
        if author_name.startswith(("ex-", "ex_")):
            # deleted users are renamed this way
            author_name = author_name[3:]

        author_id = fake_uuid(author_name)
        author: Author = {
            "id": author_id,
            "name": author_name,
            "platform": self.platform,
            "is_bot": False,
            "is_webhook": False,
        }
        return author

    @override
    def get_messages(self) -> Generator[PreMessage]:
        for post in self.get_files():
            post_id = int_to_uuid(post["id"])
            community = self.get_community(post)

            if not self.seen(post_id):
                post_date = datetime.fromtimestamp(post["date_unix"], tz=UTC)
                post_body = format_post_content(post)
                post_author = self.get_author(post)
                yield PreMessage(
                    {
                        "id": post_id,
                        "author": post_author,
                        "content": post_body,
                        "postdate": post_date,
                        "community": community,
                        "container": NULL_INT_ID,
                    }
                )

            # if comments are off, may be omitted
            for comment in post.get("comments", []):
                if comment.get("deleted"):
                    continue

                # TODO: is that right?
                # i'm not sure how comments are namespaced.
                # they _seem_ to be namespaced by the post
                # evidenced by tokipona/376, with a comment sharing the post's id
                # but it also seems like they might be namespaced by the blog?
                # so posts and comments would have totally independent IDs as a result
                comment_id = construct_comment_id(
                    self.platform["id"],
                    post_id.int,
                    comment["id"],
                )
                if self.seen(comment_id):
                    continue

                comment_content = format_comment_content(comment)
                comment_postdate = datetime.fromtimestamp(comment["date_unix"], tz=UTC)
                comment_author = self.get_author(comment)

                yield PreMessage(
                    {
                        "id": comment_id,
                        "author": comment_author,
                        "community": community,
                        "container": NULL_INT_ID,
                        "content": comment_content,
                        "postdate": comment_postdate,
                    }
                )
