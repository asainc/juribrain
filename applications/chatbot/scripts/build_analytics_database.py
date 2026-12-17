"""Execute da raiz: python -m applications.chatbot.scripts.build_analytics_database."""
import json
import sys
from pydantic import ValidationError
from applications.chatbot.backend.analytics.catalog import DEFAULT_CATALOG, load_catalog
from applications.chatbot.backend.analytics.database import build_database
from applications.chatbot.backend.analytics.diagnostics import BuildError


def main() -> int:
    """Publica uma nova versão ou apresenta diagnóstico seguro e acionável."""
    try:
        print(json.dumps(build_database(load_catalog()), indent=2, ensure_ascii=False))
    except BuildError as error:
        diagnostic = error.details
    except ValidationError as error:
        diagnostic = {'codigo': 'CATALOG_INVALID', 'arquivo': DEFAULT_CATALOG.name,
                      'campos': [{'local': '.'.join(str(v) if isinstance(v, int) or str(v).isalnum() and len(str(v)) < 40 else '<campo>' for v in item['loc']), 'tipo': item['type']} for item in error.errors(include_input=False, include_context=False)],
                      'correcao': 'Revise a sintaxe JSON, campos obrigatórios, tipos, nomes, chaves e referências do catálogo.'}
    except OSError:
        diagnostic = {'codigo': 'IO_ERROR', 'arquivo': 'analytics_catalog.json ou destino SQLite', 'correcao': 'Confira a existência, permissões, espaço em disco e se o SQLite está fechado por outro programa.'}
    except Exception as error:
        diagnostic = {'codigo': 'BUILD_ERROR', 'tipo': type(error).__name__, 'correcao': 'Revise os caminhos e a configuração; acione o suporte técnico sem compartilhar dados.'}
    else:
        return 0
    print(json.dumps({'status': 'falha', **diagnostic, 'orientacao': 'A publicação não foi concluída; a base anterior não foi substituída.'}, ensure_ascii=False, indent=2), file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
