"""Tables: found from drawn grids, or from text that lines up, and joined across pages.

grids.py    which lines on the page form a grid
drawn.py    a drawn grid to a Table
aligned.py  text in columns without a full grid to a Table
joined.py   tables that go on over a page break
cells.py    what the first two share: cell text, and the clean-up of the finished grid

Lines on the page come as (position, start, end): the y of a horizontal line with its x range,
or the x of a vertical line with its y range. Boxes are (x0, y0, x1, y1), and y grows downwards.
"""
from .aligned import add_heads_above, aligned_tables, highlighted_row, tables_between_rules
from .cells import sideways_lines
from .drawn import table_from_grid
from .grids import find_grids
from .joined import continues, flatten, join

__all__ = ["add_heads_above", "aligned_tables", "continues", "find_grids", "flatten", "highlighted_row", "join",
           "sideways_lines", "table_from_grid", "tables_between_rules"]
