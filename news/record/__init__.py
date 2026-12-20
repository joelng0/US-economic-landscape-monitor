"""Record (stage 4): the durable register of every judgment.

The one artifact that cannot be regenerated, so a shape change MIGRATES it and
never drops it. Stdlib only at module scope, so any stage can read it without
pulling in heavy dependencies or credentials.
"""
