"""Fit located text into bounded Markdown parts without repeatedly copying all earlier blocks."""

from bisect import bisect_right


class PartBuffer:
    def reset(self):
        self.mapping = []
        self.parts = []
        self.characters = 0
        self.bytes_used = len(self.header().encode("utf8"))

    def header(self):
        return f"<!-- Source text part {self.part_number}; provenance and continuation map: ../chunks.jsonl -->\n"

    def fits(self, fragment):
        # One byte is an upper bound of one token. Only pay for exact BPE near the limit.
        if self.bytes_used + len(fragment.encode("utf8")) <= self.maximum:
            return True
        # For dense records, close the part at the safe byte bound instead of
        # re-encoding every earlier cell. flush() still checks exact token counts.
        if len(self.parts) >= 64:
            return False
        return self.count(self.header() + "".join(self.parts) + fragment) <= self.maximum

    def prefix(self, fragment):
        size = bisect_right(
            range(1, len(fragment) + 1),
            self.maximum,
            key=lambda end: self.count(self.header() + fragment[:end]),
        )
        if not size or not self.fits(fragment[:size]):
            raise ValueError("Token budget cannot fit one character and chunk header")
        return fragment[:size]

    def append(self, block, position, offset, piece):
        end = offset + len(piece)
        self.mapping.append(
            dict(
                block_id=block["id"],
                locator=block["locator"],
                kind=block.get("kind", "text"),
                line_offset=position,
                source_start=offset,
                source_end=end,
                chunk_start=self.characters,
                chunk_end=self.characters + len(piece),
                continued=bool(offset or end < len(block["text"])),
            )
        )
        self.parts.append(piece)
        self.characters += len(piece)
        self.bytes_used += len(piece.encode("utf8"))
        return end

    def consume(self, block, line_offset, offset):
        text = block["text"]
        while offset < len(text):
            if self.characters >= 1048576 or len(self.mapping) >= 2048:
                self.flush()
            fragment = text[offset : offset + 32768]
            if self.fits(fragment):
                offset = self.append(block, line_offset, offset, fragment)
            elif self.parts:
                self.flush()
            else:
                offset = self.append(block, line_offset, offset, self.prefix(fragment))
                self.flush()
