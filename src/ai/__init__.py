"""Optional, local-only AI integration boundaries.

The deterministic wealth ledger and policy engine do not depend on this
package.  These exports only provide context formatting and an explicitly
enabled localhost Ollama explanation adapter.
"""

from src.ai.context import ContextBuilder
from src.ai.ollama import OllamaAdapter

__all__ = ["ContextBuilder", "OllamaAdapter"]
