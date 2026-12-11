"""Execute da raiz: python -m applications.chatbot.scripts.build_analytics_database."""
import json
import sys
from applications.chatbot.backend.analytics.catalog import load_catalog
from applications.chatbot.backend.analytics.database import build_database


def main() -> int:
    """Publica uma nova versão e apresenta somente metadados técnicos."""
    try:
        print(json.dumps(build_database(load_catalog()), indent=2, ensure_ascii=False))
    except Exception as error:
        # Não apresenta linhas, valores de dados ou traceback em terminais compartilhados.
        print(f'Importação não concluída ({type(error).__name__}). Verifique dependência, catálogo, tipos, chaves e arquivos; a base anterior foi preservada.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
