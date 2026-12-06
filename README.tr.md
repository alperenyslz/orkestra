# Orkestra.sh

**One conductor. Every model.**

![Kurulum, kendi enstrümanlarınızı ekleme, plan rotalama](docs/assets/demo.gif)

Bir kodlama görevini Claude Code, Codex CLI veya Gemini CLI oturumuna verin. Oturum bir plan hazırlar ve onayınızdan sonra işleri ayrı Git worktree'lerine dağıtır. Değişiklikleri doğrular, gerektiğinde farklı bir model ailesine inceletir ve sonucu raporlar. Birleştirme kararını siz verirsiniz.

## Kurulum

Git, Python 3.9 veya üstü, Bash ve desteklenen yapay zekâ araçlarından en az biri gerekir. Aşağıdaki kurulum komutunu çalıştırın.

```sh
curl -fsSL https://raw.githubusercontent.com/alperenyslz/orkestra/main/install.sh | bash
```

Git ile klonlayarak da kurabilirsiniz.

```sh
git clone https://github.com/alperenyslz/orkestra.git
cd orkestra
bash install.sh --local .
```

Kurulum sihirbazı açılmadıysa terminalde `ork-setup` çalıştırın. Orkestra komutu kuruluysa sohbetten de yapılandırabilirsiniz. Claude Code ve Gemini CLI'da `/orkestra setup`, Codex CLI'da `$orkestra setup` yazın.

## İlk görev

Projenizin dizininde seçtiğiniz aracı açın. Claude Code ve Gemini CLI'da önce `/orkestra init`, sonra `/orkestra <görev>` yazın. Codex CLI'da `$orkestra init` ve ardından `$orkestra <görev>` yazın.

Platform sınırları, gerekli araçlar ve yükseltme notları için [Bilinen sınırlamalar](docs/troubleshooting.md#known-limitations) bölümüne bakın.

[İngilizce README](README.md) · [Hızlı başlangıç](docs/quickstart.md) · [Sorun giderme](docs/troubleshooting.md)
