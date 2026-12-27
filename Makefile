.PHONY: help check net roles apps lint syntax
help:
	@echo "make check   tất cả kiểm tra: cần Python có pyyaml, ansible, ansible-lint; nft, và quyền root cho nft -c"
	@echo "make apps    sinh lại ansible/apps sau khi sửa tools/gen_apps.py"

check: net roles lint syntax

net:
	python3 tools/test_net.py

roles:
	python3 tools/test_roles.py
	cd ansible && ansible-playbook -c local -i localhost, tests/render.yml

apps:
	python3 tools/gen_apps.py

lint:
	python3 tools/gen_apps.py --check
	bash -n bin/ground
	cd ansible && ansible-lint --offline

syntax:
	cd ansible && ansible-playbook --syntax-check -i localhost, apps/*.yml playbooks/*.yml
	cd ansible && ansible-playbook --syntax-check -i localhost, push.yml
	python3 tools/gen_inventory.py --dir example inventory small -o example/generated/small/inventory
	cd example/ansible && ansible-playbook --syntax-check site.yml
