"""Is a paper free to read, and how do we know?

Every answer carries its source so the user can judge it:
  * "OpenAlex OA flag"                    — OpenAlex says the work is open access.
  * "ACM open access (publisher policy)"  — ACM made its whole Digital Library free to read on
                                            Jan 1, 2026; OpenAlex's flag is often outdated for ACM.
"""

from app.services.openalex import OpenAlexWork

ACM_DOI_PREFIX = "10.1145/"
SOURCE_OPENALEX = "OpenAlex OA flag"
SOURCE_ACM = "ACM open access (publisher policy)"


def access_status(doi: str | None, work: OpenAlexWork | None) -> tuple[bool | None, str | None, str | None]:
    """Returns (is_free_to_read, access_source, best_free_url)."""
    if work is not None and work.is_oa:
        return True, SOURCE_OPENALEX, work.oa_url or work.landing_url
    if doi and doi.startswith(ACM_DOI_PREFIX):
        return True, SOURCE_ACM, f"https://doi.org/{doi}"
    if work is not None:
        return False, SOURCE_OPENALEX, None
    return None, None, None  # no OpenAlex record and not ACM: unknown
