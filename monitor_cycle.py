import time


class PageCycle:
    DURATIONS = (30,) + (15,) * 8

    def __init__(self, page=1, clock=time.monotonic):
        self.clock = clock
        self.automatic = True
        self.select(page)

    def select(self, page, minimum=0):
        self.page = page
        self.next_at = self.clock() + max(self.DURATIONS[page - 1], minimum)

    def manual(self, page):
        self.automatic = False
        self.select(page)

    def start_automatic(self):
        self.automatic = True
        self.select(1)

    def next_page(self, page):
        return page % len(self.DURATIONS) + 1

    def advance(self):
        now = self.clock()
        while self.automatic and now >= self.next_at:
            self.page = self.next_page(self.page)
            self.next_at += self.DURATIONS[self.page - 1]
        return self.page

    def wait_ms(self, maximum):
        if not self.automatic:
            return max(1, maximum)
        return max(1, min(maximum, int((self.next_at - self.clock()) * 1000) + 1))
