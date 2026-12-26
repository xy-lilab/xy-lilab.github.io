# frozen_string_literal: true

module Jekyll
  class TranslatedPapers < Generator
    # Scholar creates the public detail pages at :high. Reuse those entries
    # so both languages inherit the same visibility rules and bibliography.
    priority :normal

    def generate(site)
      template = File.basename(site.config.dig("scholar", "details_layout"), ".html")
      site.pages.grep(Scholar::Details).each do |paper|
        mirror = PageWithoutAFile.new(site, site.source, "zh#{paper.url}", "index.html")
        mirror.content = ""
        mirror.data.merge!(paper.data, "layout" => template, "lang" => "zh")
        site.pages << mirror
      end
    end
  end
end
