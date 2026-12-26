# frozen_string_literal: true

module TeamRoles
  def team_roles(entry, members)
    names = ->(field) { entry[field].to_s.split(";").map(&:strip).reject(&:empty?).uniq }
    roster = members.map { |member| member["name_en"] }
    team = names.call("lab_authors") & roster
    first = names.call("first_author")
    # A checked first-listed student need not have a public People profile.
    verified_first = entry["verified_first_author"].to_s.strip
    team |= [verified_first] if !verified_first.empty? && first.first == verified_first
    corr = names.call("corresponding_author")
    # Older auto imports assumed the final author always handled correspondence.
    evidence = !entry["role_verified"].to_s.empty?
    corr = [] unless evidence
    first = first.take(1) unless evidence
    equal = evidence ? names.call("equal_contributors") & team : []
    ordinary = evidence ? names.call("lab_collaborators") & team : []
    {
      (first.size > 1 ? "co_first" : "first") => first & team,
      (corr.size > 1 ? "co_corresponding" : "corresponding") => corr & team,
      "equal_contribution" => equal,
      "collaborator" => ordinary - first - corr - equal,
      "pending" => team - first - corr - ordinary - equal
    }.reject { |_, authors| authors.empty? }.to_a
  end
end

Liquid::Template.register_filter(TeamRoles)
