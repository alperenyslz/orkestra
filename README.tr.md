<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <img alt="Orkestra.sh: One conductor. Every model." src="docs/assets/banner-light.svg" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/alperenyslz/orkestra/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/alperenyslz/orkestra/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/alperenyslz/orkestra/releases"><img alt="Release" src="https://img.shields.io/github/v/release/alperenyslz/orkestra?color=f5a524"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-7aa2ff"></a>
  <img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-3a63d8">
  <img alt="macOS and Linux" src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux-57606a">
</p>

![Kurulum, kendi enstrümanlarınızı ekleme, plan rotalama](docs/assets/demo.gif)

Bir kodlama görevini Claude Code, Codex CLI veya Gemini CLI oturumuna verin. Oturum bir plan hazırlar ve onayınızdan sonra işleri ayrı Git worktree'lerine dağıtır. Değişiklikleri doğrular, gerektiğinde farklı bir model ailesine inceletir ve sonucu raporlar. Birleştirme kararını siz verirsiniz.

## Nasıl çalışır

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/how-it-works-dark.svg">
  <img alt="How it works: you describe a task, the conductor plans it, you approve, instruments work in their own worktrees, the result is verified and reviewed by a different model family, and you decide the merge." src="docs/assets/how-it-works-light.svg" width="100%">
</picture>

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
