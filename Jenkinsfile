/*
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements.  See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

/**
 Test modules and groups.

 Use command "mvn -fae -Dexec.executable='echo' -Dexec.args='${project.artifactId}' exec:exec -q" to revisit

 Ambari WebUI ->  ambari-web, ambari-admin
 Ambari Agent ->  ambari-agent, ambari-utility
 Ambari Server -> ambari-server, ambari-views
 ServiceAdvisor -> ambari-serviceadvisor
 Ambari LogSearch ->  (cd) -> ambari-logsearch
 Ambari Infra -> (cd) -> ambari-infra


 Ambari Server JTest Profiles: FastTests, SlowTests, NonFastTests, AlertTests, AmbariUpgradeTests, BlueprintTests, KerberosTests, MetricsTests,  StackUpgradeTests

 Jenkins Plugins required:
 - JIRA Steps, https://plugins.jenkins.io/jira-steps/
 - Jenkins Multibranch pipeline
 **/
pipeline {
    agent {
        node {
            label 'Hadoop'
        }
    }

    tools {
        maven 'maven_3_latest'
        jdk 'jdk_17_latest'
    }

    environment {
     TEMP='/tmp'
     TEMPDIR='/tmp'
     TMP='/tmp'
     TMPDIR='/tmp'
     // Isolate frontend tools from corruption in the shared agent cache.
     FRONTEND_MAVEN_REPO="${WORKSPACE}/target/frontend-maven-repository"
    }

    stages {
        stage('Find and Run Ruff') {
            steps {
                script {
                    sh 'dev-support/ambari-python-build -m venv --clear target/jenkins-python-build-venv'
                    sh 'target/jenkins-python-build-venv/bin/python -m pip install --only-binary=:all: --require-hashes --requirement requirements-tooling.txt'
                    sh 'target/jenkins-python-build-venv/bin/python -m pip install --only-binary=:all: --require-hashes --requirement requirements-build.lock'
                    echo "Contents of the Python build environment:"
                    sh 'ls -l target/jenkins-python-build-venv/bin'
                }
            }
        }

        stage('Ruff Check') {
            steps {
                withEnv(["PATH+PYTHONBUILD=${env.WORKSPACE}/target/jenkins-python-build-venv/bin"]) {
                    sh 'target/jenkins-python-build-venv/bin/python dev-support/check_python_dependency_metadata.py'
                    sh "target/jenkins-python-build-venv/bin/python -m unittest discover -s dev-support -p 'test_*.py'"
                    sh 'ruff --version'
                    sh 'mvn exec:exec@ruff-check -Pruff-check -pl :ambari -DskipTests -Dmaven.install.skip=true'
                }
            }
        }
        stage('Pre-Build Deps') {
            parallel{
                stage('JIRA Integration') {
                    steps {
                       publishPRLink env.CHANGE_ID, env.CHANGE_URL, env.CHANGE_TITLE
                    }
                }
                stage('Ambari Service Advisor') {
                    steps {
                        sh 'mvn -T 3C -am install -pl ambari-serviceadvisor -DskipSurefireTests -DskipPythonTests -Dmaven.test.failure.ignore -DskipTests -DskipUiBuild=true -Dfindbugs.skip -Drat.skip -Dmaven.artifact.threads=10'
                    }
                }
            }
        }

        // Rat & Checkstyle is not really like multi-threading due to high possiblity of false possitives.
        stage('RAT') {
            steps{
                sh 'mvn org.apache.rat:apache-rat-plugin:check -Dmaven.artifact.threads=10'
            }
        }

        stage('Java Dependency SBOM') {
            steps {
                sh 'mvn -B -Psbom -DskipTests -DskipPythonTests -DskipAdminWebTests=true -DskipUiBuild=true -Drat.skip org.cyclonedx:cyclonedx-maven-plugin:2.9.1:makeAggregateBom'
                archiveArtifacts artifacts: 'target/ambari-sbom.json', fingerprint: true
            }
        }

        stage('Ambari Agent Tests') {
            steps {
                sh 'mvn -Dmaven.test.failure.ignore=true -am test -pl ambari-agent -DskipAdminWebTests=true -DskipUiBuild=true -Dmaven.artifact.threads=10 -Drat.skip'
            }
        }

        stage('Ambari Server PyTests') {
            steps {
                sh 'mvn clean -am test -pl ambari-server -DskipSurefireTests -Dmaven.test.failure.ignore -Dmaven.artifact.threads=10 -Drat.skip -Dcheckstyle.skip -DskipAdminWebTests=true -DskipUiBuild=true'
            }
        }

        stage('Ambari Java Tests') {
            steps {
                // Isolated forks keep static state and embedded databases from leaking between test classes.
                sh 'mvn -B -am test -pl ambari-server,ambari-funtest -DforkCount=8 -DreuseForks=false -DskipPythonTests -DskipFunctionalTests=false -Dmaven.artifact.threads=10 -Drat.skip -DskipAdminWebTests=true -DskipUiBuild=true'
            }
        }

        stage('Prepare React UI Toolchain') {
            steps {
                sh '''
                    flock "$HOME/.m2/.frontend-install.lock" mvn -B -Dmaven.repo.local="$FRONTEND_MAVEN_REPO" -pl ambari-web com.github.eirslett:frontend-maven-plugin:1.11.0:install-node-and-npm@install-node-and-npm-react ||
                      flock "$HOME/.m2/.frontend-install.lock" mvn -B -Dmaven.repo.local="$FRONTEND_MAVEN_REPO" -pl ambari-web com.github.eirslett:frontend-maven-plugin:1.11.0:install-node-and-npm@install-node-and-npm-react
                    '''
            }
        }

        stage('React UI Tests') {
            parallel {
                stage('Ambari Admin React UI') {
                    steps {
                        sh 'flock "$HOME/.m2/.frontend-install.lock" mvn -B -Dmaven.repo.local="$FRONTEND_MAVEN_REPO" -pl ambari-admin com.github.eirslett:frontend-maven-plugin:1.11.0:install-node-and-npm@install-node-and-npm-react'
                        dir('ambari-admin/src/main/resources/ui/ambari-admin') {
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js ci --no-audit --no-fund'
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js test -- --run --maxWorkers=4'
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js run build'
                        }
                    }
                }
                stage('Ambari React UI') {
                    steps {
                        sh 'flock "$HOME/.m2/.frontend-install.lock" mvn -B -Dmaven.repo.local="$FRONTEND_MAVEN_REPO" -pl ambari-web com.github.eirslett:frontend-maven-plugin:1.11.0:install-node-and-npm@install-node-and-npm-react'
                        dir('ambari-web/latest') {
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js ci --no-audit --no-fund'
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js test -- --maxWorkers=4'
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js run build'
                        }
                    }
                }
                stage('Files React View') {
                    steps {
                        sh 'flock "$HOME/.m2/.frontend-install.lock" mvn -B -Dmaven.repo.local="$FRONTEND_MAVEN_REPO" -f contrib/views/files/pom.xml com.github.eirslett:frontend-maven-plugin:1.11.0:install-node-and-npm@install-node-and-npm'
                        dir('contrib/views/files/src/main/resources/ui') {
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js ci --no-audit --no-fund'
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js test -- --maxWorkers=4'
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js run build'
                        }
                    }
                }
                stage('Capacity Scheduler React View') {
                    steps {
                        sh 'flock "$HOME/.m2/.frontend-install.lock" mvn -B -Dmaven.repo.local="$FRONTEND_MAVEN_REPO" -f contrib/views/capacity-scheduler/pom.xml com.github.eirslett:frontend-maven-plugin:1.11.0:install-node-and-npm@install-node-and-npm'
                        dir('contrib/views/capacity-scheduler/src/main/resources/ui') {
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js ci --no-audit --no-fund'
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js test -- --minWorkers=1 --maxWorkers=4'
                            sh './node/node ./node/node_modules/npm/bin/npm-cli.js run build'
                        }
                    }
                }
            }
        }
    }
}

@NonCPS
def publishPRLink(change_id, change_url, change_title) {
    println "Change id: $change_id, title: $change_title, url: $change_url"
    def jira_num = change_title =~  /(?i)^\[*(?<JIRA>AMBARI\-\d+)/

    jira_num = jira_num.find() ? jira_num.group("JIRA") : ""
    println "JIRA ID: $jira_num"

    if (jira_num) {
        // tip: https://developer.atlassian.com/server/jira/platform/jira-rest-api-for-remote-issue-links/
        // globalId is required for JIRA to distinguish 2 same links and do not stack new objects
        def remoteLink = [
            globalId    : "system=$change_url",
            object      : [url  :  change_url,
                            title: "GitHub PR#$change_id",
                            icon : [
                                    url16x16: "https://github.com/favicon.ico",
                                    title   : "GitHub PR#$change_id"
                            ]
            ]
        ]
        jiraNewIssueRemoteLink idOrKey: jira_num, remoteLink: remoteLink, site: "JIRA"
    } else {
        println """
        ======failed to add link to jira
        Ooops, no jira id found :(
        ============================="""
        pullRequest.comment("Pull request summary '${change_title}' doesn't contain JIRA Number in format 'AMBARI-xxxxx' at the beginning, please, create the JIRA issue and update pull request summary")
    }
}
