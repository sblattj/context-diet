"""Find the script tree and put lib/ on sys.path, from a checkout or an installed wheel.

Checkout:  <repo>/context_diet/commands/x.py, scripts at <repo>/measure, <repo>/lib ...
Installed: <site>/context_diet/commands/x.py, scripts copied to <site>/context_diet/measure ...
"""
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
PKG = os.path.dirname(HERE)


def tree_root():
    if os.path.isdir(os.path.join(PKG, "lib")):
        return PKG
    return os.path.dirname(PKG)


def use_lib():
    """Make `import cli`, `import ccpaths`, `import tokens` work; return the tree root."""
    root = tree_root()
    lib = os.path.join(root, "lib")
    if lib not in sys.path:
        sys.path.insert(0, lib)
    return root


def script(rel):
    """Absolute path of a script in the tree, e.g. script("measure/start_tokens.py")."""
    return os.path.join(tree_root(), rel)
