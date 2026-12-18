.PHONY: verificar pacotes
verificar:
	@set -e; tmp=$$(mktemp -d); trap 'rm -rf "$$tmp"' EXIT; \
	for case in tests/test-*.c; do \
		$(CC) -std=c11 -Wall -Werror "$$case" -o "$$tmp/test"; "$$tmp/test"; \
	done
	bash -n linux/testar-gpu-t1-linux.sh
	python3 linux/test_iluminacao.py
	python3 -m unittest discover -s ../tests -p 'test_storm570.py'
	python3 linux/stormctl.py perfil aplicar perfis-linux/M4T1-GPU30-T1-35.json --minutos 1 --simular
	python3 linux/stormctl.py perfil-luz aplicar perfis-iluminacao/wasd-vermelho-raindrop.json --simular

pacotes:
	sh empacotamento/gerar-dkms.sh
	sh empacotamento/gerar-deb.sh
